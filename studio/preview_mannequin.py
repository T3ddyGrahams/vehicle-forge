"""Depth-tested OpenGL 2.1 occupant pass with a single reusable vertex stream."""
import ctypes
import numpy as np
from OpenGL import GL as gl
from OpenGL.GL.shaders import compileShader,compileProgram


_VERTEX="""#version 120
varying vec3 N,C,P;
void main(){
    gl_Position=ftransform();
    N=gl_Normal;
    P=gl_Vertex.xyz;
    C=gl_Color.rgb;
}"""

_FRAGMENT="""#version 120
varying vec3 N,C,P;
uniform vec3 eye,key;
uniform float opacity;
void main(){
    vec3 n=normalize(N), v=normalize(eye-P);
    vec3 h=normalize(v+key);
    float facing=max(0.,dot(n,v));
    float diffuse=max(0.,dot(n,key));
    float spec=pow(max(0.,dot(n,h)),36.);
    float edge=.19*pow(1.-facing,3.);
    vec3 value=C*(.52+.49*diffuse)+.14*spec+vec3(.39,.89,.92)*edge;
    gl_FragColor=vec4(value,opacity);
}"""


def figure(pose,body,mid,basis,units,*,eyes=False):
    from mannequin_mesh import mesh
    from seat_pose import Body
    if pose.origin!="Estimated":body=Body()
    data=pose.joints
    if eyes:
        data={k:v for k,v in data.items() if k!="SKEL_Head"}
    xyz,normals,rgb,indices=mesh(data,height=body.height,width=body.width,units=units,
                                grip=pose.driver,yaw=pose.yaw)
    stream=np.empty((len(xyz),9),dtype=np.float32)
    stream[:,:3]=(xyz-mid)@basis
    stream[:,3:6]=normals@(basis/np.linalg.norm(basis[0]))
    stream[:,6:]=rgb
    return stream,indices


def skeleton(pose,mid,basis):
    from occupant_pose import CHAINS
    colour=(.99,.74,.36) if pose.origin!="Estimated" else (.27,1.,.88)
    joints={k:(p-mid)@basis for k,p in pose.joints.items()}
    for chain in CHAINS:
        points=[joints[name] for name in chain if name in joints]
        for a,b in zip(points,points[1:]):
            yield colour,a,b


class FigurePass:
    def __init__(self):
        self.program=compileProgram(compileShader(_VERTEX,gl.GL_VERTEX_SHADER),
                                    compileShader(_FRAGMENT,gl.GL_FRAGMENT_SHADER))
        self.vertices,self.triangles=map(int,gl.glGenBuffers(2))
        self.inputs={name:gl.glGetUniformLocation(self.program,name) for name in ("eye","key","opacity")}
        self.last=None
        self.count=0

    def destroy(self):
        gl.glDeleteBuffers(2,[self.vertices,self.triangles])
        gl.glDeleteProgram(self.program)
        self.last=None

    def render(self,view,figures):
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER,self.vertices)
        gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER,self.triangles)
        if self.last is not figures:
            streams,faces=[],[]
            offset=0
            for vertices,triangles in figures:
                streams.append(vertices)
                faces.append(triangles+offset)
                offset+=len(vertices)
            stream=np.concatenate(streams)
            indices=np.concatenate(faces)
            gl.glBufferData(gl.GL_ARRAY_BUFFER,stream.nbytes,stream,gl.GL_DYNAMIC_DRAW)
            gl.glBufferData(gl.GL_ELEMENT_ARRAY_BUFFER,indices.nbytes,indices,gl.GL_DYNAMIC_DRAW)
            self.count=indices.size
            self.last=figures
        gl.glUseProgram(self.program)
        gl.glUniform3f(self.inputs["eye"],*view.preview_eye)
        key=view.cabin_key
        gl.glUniform3f(self.inputs["key"],*key)
        gl.glUniform1f(self.inputs["opacity"],.48 if view.cabin_transparent else 1.)
        previous=gl.glIsEnabled(gl.GL_CULL_FACE)
        gl.glDisable(gl.GL_CULL_FACE)
        for channel in (gl.GL_VERTEX_ARRAY,gl.GL_NORMAL_ARRAY,gl.GL_COLOR_ARRAY):
            gl.glEnableClientState(channel)
        gl.glVertexPointer(3,gl.GL_FLOAT,36,ctypes.c_void_p(0))
        gl.glNormalPointer(gl.GL_FLOAT,36,ctypes.c_void_p(12))
        gl.glColorPointer(3,gl.GL_FLOAT,36,ctypes.c_void_p(24))
        # Fill depth first so overlapping limbs never accumulate alpha.
        if view.cabin_transparent:
            gl.glColorMask(False,False,False,False)
            gl.glDrawElements(gl.GL_TRIANGLES,self.count,gl.GL_UNSIGNED_INT,None)
            gl.glColorMask(True,True,True,True)
            gl.glDepthFunc(gl.GL_LEQUAL)
        gl.glDrawElements(gl.GL_TRIANGLES,self.count,gl.GL_UNSIGNED_INT,None)
        gl.glDepthFunc(gl.GL_LESS)
        for channel in (gl.GL_VERTEX_ARRAY,gl.GL_NORMAL_ARRAY,gl.GL_COLOR_ARRAY):
            gl.glDisableClientState(channel)
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER,0)
        gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER,0)
        if previous:gl.glEnable(gl.GL_CULL_FACE)
        gl.glUseProgram(0)
