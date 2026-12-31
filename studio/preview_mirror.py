"""Camera-dependent planar return for smooth floors, using existing scene buffers.

The reflected camera only needs the opaque part of the assembly. At the
roughness of polished concrete its diffuse colour, silhouettes and strongest
specular reflections dominate. No second vehicle, pose or texture upload.
"""
import ctypes
from OpenGL import GL as g
from OpenGL.error import GLError
from OpenGL.GL.shaders import compileShader,compileProgram
from preview_shaders import COMMON


VERTEX="""#version 120
uniform float height;
varying vec3 p,n,albedo;
varying vec2 uv;
void main(){
    p=gl_Vertex.xyz;
    vec4 reflected=gl_Vertex;
    reflected.y=2.*height-p.y;
    gl_Position=gl_ModelViewProjectionMatrix*reflected;
    uv=gl_MultiTexCoord0.xy;
    n=gl_Normal;
    albedo=gl_Color.rgb;
}
"""

FRAGMENT="""#version 120
varying vec3 p,n,albedo;
varying vec2 uv;
uniform sampler2D image;
uniform vec4 pigment,finish;
""" + COMMON + """
void main(){
    if(p.y<height-.0001)discard;
    vec4 texelValue=finish.w>.5?texture2D(image,uv):vec4(1.);
    if(texelValue.a<pigment.a)discard;
    vec3 base=albedo*pigment.rgb*texelValue.rgb;
    vec3 v=perspective?normalize(eyePoint-p):eyeAxis;
    vec3 normal=normalize(n);
    if(dot(normal,v)<0.)normal=-normal;
    vec3 F=fresnel(mix(vec3(.04),base,finish.x),dot(v,normal));
    vec3 diffuse=base*(1.-finish.x)*(1.-F);
    vec3 energy=diffuse*(ambient*max(.06,.5*normal.y+.55)+sunlight*max(0.,dot(normal,sun))/PI);
    vec3 ray=reflect(-v,normal);
    energy+=environmentAt(p,ray,max(.12,finish.y))*F*reflection*finish.z;
    gl_FragColor=vec4(energy,1.);
}
"""


class FloorMirror:
    def __init__(self):
        self.depth=self.fbo=self.target=self.program=0
        self.size=self.key=None
        self.locations={}
        self.disabled=False
        self.draws=0

    def destroy(self):
        if self.fbo:g.glDeleteFramebuffers(1,[self.fbo])
        if self.depth:g.glDeleteRenderbuffers(1,[self.depth])
        if self.target:g.glDeleteTextures([self.target])
        if self.program:g.glDeleteProgram(self.program)
        self.depth=self.fbo=self.target=self.program=0
        self.key=self.size=None
        self.locations.clear()

    def loc(self,name):
        if name not in self.locations:
            self.locations[name]=g.glGetUniformLocation(self.program,name)
        return self.locations[name]

    def _allocate(self,size):
        if not self.program:
            self.program=compileProgram(compileShader(VERTEX,g.GL_VERTEX_SHADER),
                                        compileShader(FRAGMENT,g.GL_FRAGMENT_SHADER))
            self.fbo=int(g.glGenFramebuffers(1))
            self.target=int(g.glGenTextures(1))
            self.depth=int(g.glGenRenderbuffers(1))
        g.glBindFramebuffer(g.GL_FRAMEBUFFER,self.fbo)
        if size==self.size:return
        g.glBindTexture(g.GL_TEXTURE_2D,self.target)
        for key in (g.GL_TEXTURE_WRAP_S,g.GL_TEXTURE_WRAP_T):
            g.glTexParameteri(g.GL_TEXTURE_2D,key,g.GL_CLAMP_TO_EDGE)
        g.glTexParameteri(g.GL_TEXTURE_2D,g.GL_TEXTURE_MIN_FILTER,g.GL_LINEAR_MIPMAP_LINEAR)
        g.glTexParameteri(g.GL_TEXTURE_2D,g.GL_TEXTURE_MAG_FILTER,g.GL_LINEAR)
        g.glTexImage2D(g.GL_TEXTURE_2D,0,g.GL_RGBA16F,*size,0,g.GL_RGBA,g.GL_FLOAT,None)
        g.glFramebufferTexture2D(g.GL_FRAMEBUFFER,g.GL_COLOR_ATTACHMENT0,g.GL_TEXTURE_2D,self.target,0)
        g.glBindRenderbuffer(g.GL_RENDERBUFFER,self.depth)
        g.glRenderbufferStorage(g.GL_RENDERBUFFER,g.GL_DEPTH_COMPONENT24,*size)
        g.glFramebufferRenderbuffer(g.GL_FRAMEBUFFER,g.GL_DEPTH_ATTACHMENT,g.GL_RENDERBUFFER,self.depth)
        g.glBindRenderbuffer(g.GL_RENDERBUFFER,0)
        g.glDrawBuffer(g.GL_COLOR_ATTACHMENT0)
        if g.glCheckFramebufferStatus(g.GL_FRAMEBUFFER)!=g.GL_FRAMEBUFFER_COMPLETE:
            raise RuntimeError("No half-float reflection target")
        self.size=size

    def render(self,view,renderer,opaque,w,bind,eye,axis,h):
        if (self.disabled or not opaque or view.shading_mode!=0 or not w.quality
                or (not getattr(view,"perspective",False) and abs(axis[1])<.0001)
                or not w.glossy or w.reflections<=0 or w.ground_reflection<=0
                or w.ground==6 or (w.ground!=0 and w.wet<=0) or eye[1]<h
                or getattr(view,"wire",False)):
            return 0
        # Quantize dimensions so live panel drags do not reallocate every pixel.
        ratio=min((.0,.38,.68)[w.quality]*view.devicePixelRatioF(),
                  1024./max(1,view.width()),768./max(1,view.height()))
        size=tuple(max(64,round(k*ratio/32)*32) for k in (view.width(),view.height()))
        key=(tuple(view.matrix.data()),size,h,renderer.environment.map_key,w.quality,w.sun(),w.tint,w.temperature,w.direct,
             w.rotation,w.intensity,w.ambient,w.reflections,w.filtering,renderer.uploads,
             tuple(draw[2] for draw in opaque))
        if self.key==key:return self.target
        original=int(g.glGetIntegerv(g.GL_FRAMEBUFFER_BINDING))
        g.glPushAttrib(g.GL_ALL_ATTRIB_BITS)
        g.glPushClientAttrib(g.GL_CLIENT_VERTEX_ARRAY_BIT)
        try:
            g.glActiveTexture(g.GL_TEXTURE0)
            self._allocate(size)
            bind(self.program,self.loc)
            g.glUniform3f(self.loc("eyePoint"),eye[0],2.*h-eye[1],eye[2])
            g.glUniform3f(self.loc("eyeAxis"),axis[0],-axis[1],axis[2])
            g.glUniform1i(self.loc("image"),0)
            g.glDepthMask(True)
            g.glDepthFunc(g.GL_LESS)
            # The floor flips Y. Front faces in the reflected pass are CW.
            g.glFrontFace(g.GL_CW)
            g.glDisable(g.GL_CULL_FACE)
            g.glDisable(g.GL_SCISSOR_TEST)
            g.glDisable(g.GL_BLEND)
            g.glEnable(g.GL_DEPTH_TEST)
            g.glClearColor(0.,0.,0.,0.)
            g.glClear(g.GL_COLOR_BUFFER_BIT|g.GL_DEPTH_BUFFER_BIT)
            g.glViewport(0,0,*size)
            g.glClientActiveTexture(g.GL_TEXTURE0)
            g.glBindBuffer(g.GL_ARRAY_BUFFER,renderer.buffers[0])
            g.glBindBuffer(g.GL_ELEMENT_ARRAY_BUFFER,renderer.buffers[1])
            for channel in (g.GL_VERTEX_ARRAY,g.GL_NORMAL_ARRAY,g.GL_COLOR_ARRAY,g.GL_TEXTURE_COORD_ARRAY):
                g.glEnableClientState(channel)
            stride=renderer.stride
            ptr=ctypes.c_void_p
            g.glVertexPointer(3,g.GL_FLOAT,stride,ptr(0))
            g.glNormalPointer(g.GL_FLOAT,stride,ptr(12))
            g.glColorPointer(4,g.GL_FLOAT,stride,ptr(24))
            g.glTexCoordPointer(2,g.GL_FLOAT,stride,ptr(40))
            current=None
            mats=view.doc.get("materials",[]) if view.doc else []
            last=None
            for mesh,i,offset,count,refs,_ in opaque:
                state=i,tuple(map(bool,refs))
                if current!=state:
                    mat=mats[i] if 0<=i<len(mats) else {}
                    row=view.rows[i] if 0<=i<len(view.rows) else {}
                    (g.glDisable if mat.get("doubleSided",False) else g.glEnable)(g.GL_CULL_FACE)
                    cutoff=mat.get("alphaCutoff",.5) if mat.get("alphaMode")=="MASK" else -1.
                    base=row.get("linear",(.55,.55,.55,1.))
                    handle=renderer.handles[state][0]
                    if last!=handle:
                        g.glBindTexture(g.GL_TEXTURE_2D,handle)
                        last=handle
                    g.glUniform4f(self.loc("pigment"),*base[:3],cutoff)
                    coat=row.get("paintFinish",{})
                    g.glUniform4f(self.loc("finish"),row.get("metallic",0.),row.get("roughness",.65),
                                  coat.get("reflectionFactor",1.),bool(handle))
                    current=state
                g.glDrawElements(g.GL_TRIANGLES,count,g.GL_UNSIGNED_INT,ptr(offset))
            g.glBindFramebuffer(g.GL_FRAMEBUFFER,original)
            g.glBindTexture(g.GL_TEXTURE_2D,self.target)
            g.glGenerateMipmap(g.GL_TEXTURE_2D)
            self.key=key
            self.draws+=1
            return self.target
        except (RuntimeError,GLError) as exc:
            self.disabled=True
            view.warn("Floor reflections unavailable. Using environment reflections. "+str(exc))
            return 0
        finally:
            g.glBindFramebuffer(g.GL_FRAMEBUFFER,original)
            g.glUseProgram(0)
            g.glPopClientAttrib()
            g.glPopAttrib()
