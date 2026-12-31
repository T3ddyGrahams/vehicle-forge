"""Original procedural studio radiance, generated on this GL context, never downloaded.

An equirectangular RGB16F map is projected back onto the real room dimensions.
The camera, reflective surfaces and floor see the same lights with parallax.
The existing CPU environment remains usable if float targets are unavailable.
"""
from OpenGL import GL as g
from OpenGL.error import GLError
from OpenGL.GL.shaders import compileProgram, compileShader

ROOMS={"Photo Studio":1, "Service garage":2, "Neutral studio":3}

# Distances in normalized scene units (the longest model axis spans 3.1).
# The panorama is sampled from an interior point just above the roof line.
GEOMETRY="""
const vec3 roomSize=vec3(5.4,2.4,4.7);
const float probeHeight=1.05;
float wallDistance(vec3 origin,vec3 direction){
    vec3 reach=vec3(roomSize.x,roomSize.y,roomSize.z);
    vec3 side=mix(vec3(-reach.x,-probeHeight,-reach.z),reach,step(vec3(0.),direction));
    vec3 travel=(side-origin)/(direction+mix(vec3(-1.e-7),vec3(1.e-7),step(vec3(0.),direction)));
    return min(travel.x,min(travel.y,travel.z));
}
"""

VERTEX="""#version 120
varying vec2 uv;
void main(){
    gl_Position=gl_Vertex;
    uv=gl_Vertex.xy*.5+.5;
}
"""

# Shared with the orthographic inspector, where the direct softboxes
# would cover the wall. Their light still reaches all reflective surfaces.
PANELS="""
float card(vec2 p,vec2 size,float feather){
    vec2 d=abs(p)-size;
    return 1.-smoothstep(-feather,feather,max(d.x,d.y));
}
float seam(float x,float width){
    return 1.-smoothstep(.0,width,abs(fract(x+.5)-.5));
}
float grainAt(vec2 xy,float scale){
    return texture2D(grain,xy*scale).a-.5;
}
float panelTexture(vec2 p){
    float stone=grainAt(p,.23)*.13+grainAt(p,.96)*.16+grainAt(p,3.8)*.16;
    stone+=(texture2D(grain,p*.27).b-.5)*.24;
    return .97+stone;
}
vec3 studioWall(vec2 wall,bool garage){
    float lightPool=exp(-pow(abs(wall.x-2.)*.44,2.)-pow(abs(wall.y-1.6)*.88,2.));
    float bounce=.072*exp(-abs(wall.y-.37)*1.5);
    float indirect=.023+.062*smoothstep(.3,2.8,wall.y)+.56*bounce;
    vec3 cement=vec3(.84,.88,.96)*panelTexture(wall);
    vec2 panel=wall/vec2(1.3,1.22);
    float joints=max(seam(panel.x,.016),seam(panel.y,.016));
    float edgeLight=max(seam(panel.x-.008,.008),seam(panel.y-.007,.008));
    float plugs=card(abs(fract(panel)-.5)-vec2(.374,.372),vec2(.007),.004);
    float contact=.32+.68*smoothstep(.0,.35,wall.y);
    cement*=contact*(1.-.50*joints-.19*plugs+.17*edgeLight);
    if(garage){
        float win=card(wall-vec2(0.,1.98),vec2(3.8,.74),.044);
        float grate=max(seam(wall.x*1.6,.044),seam(wall.y*1.6,.027));
        float safety=card(wall-vec2(0.,.59),vec2(6.,.058),.008);
        return cement*indirect+vec3(.49,.19,.023)*safety+vec3(.9,1.34,1.9)*win*(1.-grate);
    }
    // Barn doors cut a diagonal edge into the soft pool on the back wall.
    float soft=clamp(.24-(wall.y-1.75)*.14,.055,.35);
    float flag=smoothstep(-soft,soft,wall.y-(wall.x*.54+.73));
    float wash=(1.-flag)*lightPool*.43;
    return cement*(indirect+wash);
}
"""

FRAGMENT="""#version 120
uniform int variant;
uniform sampler2D grain;
varying vec2 uv;
""" + GEOMETRY + PANELS + """
vec3 environment(vec3 p){
    bool ceiling=p.y>roomSize.y-.001;
    bool floorPlane=p.y<-probeHeight+.001;
    bool lateral=abs(p.x)>roomSize.x-.001;
    vec2 wall=vec2(lateral?p.z:p.x,p.y+probeHeight);
    vec2 plane=vec2(abs(p.x),p.z);
    if(variant==3){
        vec3 neutral=vec3(.16+.27*smoothstep(-1.,1.,p.y));
        if(ceiling)neutral+=vec3(3.1);
        if(lateral)neutral+=vec3(1.7*card(wall-vec2(0.,2.2),vec2(3.4,.74),.24));
        return neutral;
    }
    if(floorPlane){
        float spill=exp(-dot(p.xz,p.xz)*.12);
        return vec3(.78,.83,.90)*(.05+.18*spill)*panelTexture(p.xz);
    }
    if(ceiling){
        vec3 top=vec3(.10,.112,.127);
        if(variant==2){
            float bar=card(vec2(mod(p.x+.6,1.2)-.6,p.z),vec2(.042,3.5),.016);
            return top+vec3(7.7,9.3,10.8)*bar;
        }
        // Softboxes run the length of the car. Thin adjacent tubes give
        // clearcoat edges a separate, much smaller specular highlight.
        float key=card(plane-vec2(1.48,-.25),vec2(.098,3.15),.014);
        float edge=card(plane-vec2(1.71,-.25),vec2(.041,3.15),.012);
        float kicker=card(plane-vec2(0.,-3.85),vec2(3.15,.104),.02);
        float fill=card(plane-vec2(0.,3.02),vec2(1.06,.22),.04);
        return top+vec3(.93,.95,1.)*(key*(p.x<0.?12.2:9.1)+14.*edge+10.*kicker+4.4*fill);
    }
    vec3 result=studioWall(wall,variant==2);
    if(variant==2)return result;
    float bar=card(vec2(abs(wall.x),wall.y)-vec2(3.86,1.03),vec2(.15,.64),.058);
    result+=vec3(3.7,3.8,4.2)*bar;
    if(lateral){
        float rim=card(wall-vec2(.0,2.34),vec2(3.05,.094),.015);
        float fill=card(wall-vec2(-.76,1.55),vec2(2.58,.081),.012);
        result+=vec3(7.4,7.44,7.55)*fill;
        float strip=card(wall-vec2(.0,1.83),vec2(2.32,.031),.013);
        float column=card(wall-vec2(-3.55,1.3),vec2(.23,1.13),.04);
        result+=vec3(.98,.99,1.)*(rim*6.6+strip*8.6+column*5.8);
    }else if(p.z>0.){
        // A grazing source outside the camera wall gives dark paint and
        // chrome a well-defined horizon across their curved side panels.
        float blade=card(wall-vec2(-4.18,1.18),vec2(.86,.053),.018);
        float accent=card(wall-vec2(-4.18,1.39),vec2(.86,.025),.012);
        result+=vec3(.85,.94,1.)*(blade*7.5+accent*5.);
    }else if(p.z<0.){
        float side=card(vec2(abs(wall.x),wall.y)-vec2(2.5,1.94),vec2(.21,1.),.031);
        result+=vec3(4.,4.2,4.55)*side;
    }
    return result;
}
void main(){
    vec2 a=(uv-.5)*vec2(6.28318530718,-3.14159265359);
    vec3 r=vec3(sin(a.x)*cos(a.y),sin(a.y),cos(a.x)*cos(a.y));
    vec3 p=r*wallDistance(vec3(0.),r);
    gl_FragColor=vec4(environment(p),1.);
}
"""


class LightStage:
    def __init__(self):
        self.program=0
        self.disabled=False
        self.builds=0

    def destroy(self):
        if self.program:g.glDeleteProgram(self.program)
        self.program=0

    def render(self,view,grain,variant,width):
        if self.disabled or not variant:return 0
        target=fbo=0
        original=int(g.glGetIntegerv(g.GL_FRAMEBUFFER_BINDING))
        active=int(g.glGetIntegerv(g.GL_CURRENT_PROGRAM))
        # Draw-buffer selection belongs to the temporary FBO. Restoring all
        # attributes on Qt's FBO can raise GL_INVALID_OPERATION on software GL.
        g.glPushAttrib(g.GL_ENABLE_BIT | g.GL_VIEWPORT_BIT | g.GL_TEXTURE_BIT)
        try:
            if not self.program:
                self.program=compileProgram(compileShader(VERTEX,g.GL_VERTEX_SHADER),
                                            compileShader(FRAGMENT,g.GL_FRAGMENT_SHADER))
            target=int(g.glGenTextures(1))
            fbo=int(g.glGenFramebuffers(1))
            g.glBindFramebuffer(g.GL_FRAMEBUFFER,fbo)
            g.glActiveTexture(g.GL_TEXTURE0)
            g.glBindTexture(g.GL_TEXTURE_2D,target)
            g.glTexParameteri(g.GL_TEXTURE_2D,g.GL_TEXTURE_MIN_FILTER,g.GL_LINEAR_MIPMAP_LINEAR)
            g.glTexParameteri(g.GL_TEXTURE_2D,g.GL_TEXTURE_MAG_FILTER,g.GL_LINEAR)
            g.glTexParameteri(g.GL_TEXTURE_2D,g.GL_TEXTURE_WRAP_T,g.GL_CLAMP_TO_EDGE)
            g.glTexImage2D(g.GL_TEXTURE_2D,0,g.GL_RGBA16F,width,width//2,0,g.GL_RGBA,g.GL_FLOAT,None)
            g.glFramebufferTexture2D(g.GL_FRAMEBUFFER,g.GL_COLOR_ATTACHMENT0,g.GL_TEXTURE_2D,target,0)
            g.glDrawBuffer(g.GL_COLOR_ATTACHMENT0)
            if g.glCheckFramebufferStatus(g.GL_FRAMEBUFFER)!=g.GL_FRAMEBUFFER_COMPLETE:
                raise RuntimeError("No half-float colour target")
            g.glUseProgram(self.program)
            g.glDisable(g.GL_CULL_FACE)
            g.glDisable(g.GL_DEPTH_TEST)
            g.glDisable(g.GL_BLEND)
            g.glDisable(g.GL_SCISSOR_TEST)
            g.glViewport(0,0,width,width//2)
            g.glUniform1i(g.glGetUniformLocation(self.program,"variant"),variant)
            g.glUniform1i(g.glGetUniformLocation(self.program,"grain"),0)
            g.glBindTexture(g.GL_TEXTURE_2D,grain)
            g.glBegin(g.GL_QUADS)
            for x,y in ((-1,-1),(1,-1),(1,1),(-1,1)):
                g.glVertex2f(x,y)
            g.glEnd()
            g.glBindFramebuffer(g.GL_FRAMEBUFFER,original)
            g.glBindTexture(g.GL_TEXTURE_2D,target)
            g.glGenerateMipmap(g.GL_TEXTURE_2D)
            self.builds+=1
            return target
        except (RuntimeError,GLError) as exc:
            self.disabled=True
            if target:g.glDeleteTextures([target])
            view.warn("High dynamic range studio unavailable. Using the soft studio. "+str(exc))
            return 0
        finally:
            g.glBindFramebuffer(g.GL_FRAMEBUFFER,original)
            if fbo:g.glDeleteFramebuffers(1,[fbo])
            g.glUseProgram(active)
            g.glPopAttrib()
