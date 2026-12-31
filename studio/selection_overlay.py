"""Depth-tested mesh selection for the OpenGL 2.1 compatibility viewport."""
import ctypes

from OpenGL import GL as gl
from OpenGL.GL.shaders import compileProgram, compileShader
from PySide6.QtOpenGL import QOpenGLFramebufferObject as Framebuffer, QOpenGLFramebufferObjectFormat

# One viewport-sized mask, independent of the scene's MSAA and transparency.
# Red: the nearest surface is selected. Alpha: coverage of its triangle edges.
# Reuse the main pass's position, colour and base UV streams, including glTF masks.
MASK_VERTEX = """#version 120
varying vec2 uv, opacityUV;
varying float alpha;
void main(){
    gl_Position=ftransform();
    uv=gl_MultiTexCoord0.xy;
    alpha=gl_Color.a;
    opacityUV=gl_MultiTexCoord6.zw;
}
"""
MASK_FRAGMENT = """#version 120
varying vec2 uv, opacityUV;
varying float alpha;
uniform sampler2D albedo, opacityMap;
uniform bool masked;
uniform vec3 coverage; // alpha threshold, factor, textured
uniform vec2 mark;
void main(){
    if(coverage.x>=0.){
        float a=coverage.y*alpha;
        if(coverage.z>0.) a*=texture2D(albedo,uv).a;
        if(masked) a*=texture2D(opacityMap,opacityUV).r;
        if(a<coverage.x) discard;
    }
    gl_FragColor=vec4(mark.x,0.,0.,mark.y);
}
"""
SCREEN_VERTEX = """#version 120
varying vec2 uv;
void main(){
    gl_Position=gl_Vertex;
    uv=gl_Vertex.xy*.5+.5;
}
"""
SCREEN_FRAGMENT = """#version 120
varying vec2 uv;
uniform sampler2D mask;
uniform vec2 pixel;
uniform float scale;
uniform bool wire;

// Sample inside the visible silhouette only. Never paint across an occluder.
float edge(vec2 p){
    vec2 d=p*.707107;
    vec2 x=vec2(p.x,0.), y=vec2(0.,p.y);
    vec2 e=vec2(d.x,-d.y);
    float m=min(min(texture2D(mask,uv+x).r,texture2D(mask,uv-x).r),
                min(texture2D(mask,uv+y).r,texture2D(mask,uv-y).r));
    m=min(m,min(texture2D(mask,uv+d).r,texture2D(mask,uv-d).r));
    return 1.-min(m,min(texture2D(mask,uv+e).r,texture2D(mask,uv-e).r));
}
void main(){
    vec4 center=texture2D(mask,uv);
    if(center.r<.5) discard;
    vec3 accent=vec3(.28,1.,.84); // Studio's legacy wire selection
    vec3 ink=vec3(.015,.13,.115);
    if(wire){
        vec2 x=vec2(pixel.x*scale,0.), y=vec2(0.,pixel.y*scale);
        float density=.25*(texture2D(mask,uv+x).a+texture2D(mask,uv-x).a+
                           texture2D(mask,uv+y).a+texture2D(mask,uv-y).a);
        // Cap dense triangulation without accumulating light on shared edges.
        float line=center.a*(.86-.59*density);
        float shade=.36*smoothstep(0.,.48,density)*(1.-center.a);
        gl_FragColor=vec4(mix(ink,accent,line/max(line+shade,.0001)),line+shade);
    }else{
        float rim=edge(pixel*scale*1.85);
        float shade=edge(pixel*scale*2.85);
        gl_FragColor=vec4(mix(ink,accent,rim),max(.48*shade,.98*rim));
    }
}
"""


def program(vertex, fragment):
    return compileProgram(compileShader(vertex, gl.GL_VERTEX_SHADER),
                          compileShader(fragment, gl.GL_FRAGMENT_SHADER))


class SelectionOverlay:
    """Own only the mask, two small programs and optional lamp island indices."""
    def __init__(self):
        self.target = self.samples = None
        self.mask = self.screen = None
        self.islands = None
        self.ranges = {}
        self.offsets = {}
        self.index_buffer = None

    def destroy(self):
        self.target = self.samples = None
        for handle in (self.mask, self.screen):
            if handle:
                gl.glDeleteProgram(handle)
        if self.index_buffer:
            gl.glDeleteBuffers(1, [self.index_buffer])
        self.__init__()

    def prepare(self, width, height):
        if not self.mask:
            self.mask = program(MASK_VERTEX, MASK_FRAGMENT)
            self.mark = gl.glGetUniformLocation(self.mask, "mark")
            self.coverage = gl.glGetUniformLocation(self.mask, "coverage")
            self.opacity = gl.glGetUniformLocation(self.mask, "opacityMap")
            self.masked = gl.glGetUniformLocation(self.mask, "masked")
        if not self.screen:
            self.screen = program(SCREEN_VERTEX, SCREEN_FRAGMENT)
            self.pixel = gl.glGetUniformLocation(self.screen, "pixel")
            self.scale = gl.glGetUniformLocation(self.screen, "scale")
            self.wire = gl.glGetUniformLocation(self.screen, "wire")
        if not self.target or (self.target.width(), self.target.height()) != (width, height):
            # Match the viewport's antialiasing without slow per-line smoothing.
            # A single-sample target also supports older compatibility drivers.
            self.target = self.samples = None
            samples = min(4, int(gl.glGetIntegerv(gl.GL_SAMPLES)))
            if samples > 1 and Framebuffer.hasOpenGLFramebufferBlit():
                fmt = QOpenGLFramebufferObjectFormat()
                fmt.setAttachment(Framebuffer.Depth)
                fmt.setSamples(samples)
                buf = Framebuffer(width, height, fmt)
                if buf.isValid():
                    self.samples = buf
            self.target = (Framebuffer(width, height) if self.samples else
                           Framebuffer(width, height, Framebuffer.Depth))
            if not self.target.isValid():
                self.target = None
                raise RuntimeError("Cannot create selection framebuffer")
            gl.glBindTexture(gl.GL_TEXTURE_2D, self.target.texture())
            for key in (gl.GL_TEXTURE_MIN_FILTER, gl.GL_TEXTURE_MAG_FILTER):
                gl.glTexParameteri(gl.GL_TEXTURE_2D, key, gl.GL_LINEAR)
            for key in (gl.GL_TEXTURE_WRAP_S, gl.GL_TEXTURE_WRAP_T):
                gl.glTexParameteri(gl.GL_TEXTURE_2D, key, gl.GL_CLAMP_TO_EDGE)
            gl.glBindTexture(gl.GL_TEXTURE_2D, 0)

    def set_islands(self, overlay, draws, bases):
        # A lamp island is a true subset of an indexed draw. Only those subsets
        # need separate indices, and only when the editor changes the selection.
        if self.islands is overlay:
            return
        self.ranges.clear()
        self.offsets.clear()
        if overlay:
            subsets = [part for part in overlay if part.indices.size != draws[part.index][3]]
            if subsets:
                if not self.index_buffer:
                    self.index_buffer = int(gl.glGenBuffers(1))
                gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER, self.index_buffer)
                size = sum(part.indices.nbytes for part in subsets)
                gl.glBufferData(gl.GL_ELEMENT_ARRAY_BUFFER, size, None, gl.GL_DYNAMIC_DRAW)
                offset = 0
                for part in subsets:
                    indices = part.indices + bases[part.index]
                    gl.glBufferSubData(gl.GL_ELEMENT_ARRAY_BUFFER, offset, indices.nbytes, indices)
                    self.offsets[id(part)] = offset
                    if part.selected:
                        self.ranges.setdefault(draws[part.index][2], []).append((offset, indices.size))
                    offset += indices.nbytes
        self.islands = overlay

    def render(self, renderer, view, draws, selected, mode):
        # The QOpenGLWidget target can be multisampled, lack stencil or already
        # hold a translucent pass. Keep all auxiliary depth writes private.
        x, y, width, height = map(int, gl.glGetIntegerv(gl.GL_VIEWPORT))
        if not width or not height:
            return
        scale = max(1., float(view.devicePixelRatioF()))
        wire = view.selection_style == "wireframe"
        target = int(gl.glGetIntegerv(gl.GL_FRAMEBUFFER_BINDING))
        gl.glPushAttrib(gl.GL_COLOR_BUFFER_BIT | gl.GL_DEPTH_BUFFER_BIT | gl.GL_ENABLE_BIT |
                        gl.GL_LINE_BIT | gl.GL_POLYGON_BIT | gl.GL_TEXTURE_BIT | gl.GL_VIEWPORT_BIT)
        try:
            gl.glActiveTexture(gl.GL_TEXTURE0)
            self.prepare(width, height)
            gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER, renderer.buffers[1])
            if not (self.samples or self.target).bind():
                raise RuntimeError("Cannot bind selection framebuffer")
            gl.glViewport(0, 0, width, height)
            gl.glUseProgram(self.mask)
            gl.glUniform1i(self.opacity, 7)
            gl.glDisable(gl.GL_BLEND)
            gl.glEnable(gl.GL_DEPTH_TEST)
            gl.glDepthFunc(gl.GL_LESS)
            gl.glDepthMask(True)
            gl.glPolygonMode(gl.GL_FRONT_AND_BACK, gl.GL_FILL)
            gl.glClearColor(0., 0., 0., 0.)
            gl.glClear(gl.GL_COLOR_BUFFER_BIT | gl.GL_DEPTH_BUFFER_BIT)
            self.draw_mask(renderer, view, draws, selected, mode, wire, scale)

            if self.samples:
                Framebuffer.blitFramebuffer(self.target, self.samples)
            gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, target)
            gl.glViewport(x, y, width, height)
            gl.glDisable(gl.GL_CULL_FACE)
            gl.glUseProgram(self.screen)
            gl.glUniform2f(self.pixel, 1./width, 1./height)
            gl.glUniform1f(self.scale, scale)
            gl.glUniform1i(self.wire, wire)
            gl.glBindTexture(gl.GL_TEXTURE_2D, self.target.texture())
            gl.glPolygonMode(gl.GL_FRONT_AND_BACK, gl.GL_FILL)
            gl.glColorMask(True, True, True, False)
            gl.glDisable(gl.GL_DEPTH_TEST)
            gl.glEnable(gl.GL_BLEND)
            gl.glBlendEquation(gl.GL_FUNC_ADD)
            gl.glBlendFunc(gl.GL_SRC_ALPHA, gl.GL_ONE_MINUS_SRC_ALPHA)
            gl.glBegin(gl.GL_TRIANGLE_STRIP)
            for a, b in ((-1,-1), (1,-1), (-1,1), (1,1)):
                gl.glVertex2f(a,b)
            gl.glEnd()
        finally:
            gl.glBindFramebuffer(gl.GL_FRAMEBUFFER, target)
            gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER, renderer.buffers[1])
            gl.glUseProgram(renderer.program)
            gl.glPopAttrib()

    def draw_mask(self, renderer, view, draws, selected, mode, wire, scale):
        lines = []
        partial = []
        last_mark = last_coverage = None

        def draw(offset, count, coverage):
            nonlocal last_coverage
            if coverage != last_coverage:
                cutoff, factor, handle, opacity, cull = coverage
                (gl.glEnable if cull else gl.glDisable)(gl.GL_CULL_FACE)
                gl.glUniform1i(self.masked, bool(opacity))
                gl.glActiveTexture(gl.GL_TEXTURE7)
                gl.glBindTexture(gl.GL_TEXTURE_2D, opacity)
                gl.glActiveTexture(gl.GL_TEXTURE0)
                gl.glUniform3f(self.coverage, cutoff, factor, float(bool(handle)))
                gl.glBindTexture(gl.GL_TEXTURE_2D, handle)
                last_coverage = coverage
            gl.glDrawElements(gl.GL_TRIANGLES, count, gl.GL_UNSIGNED_INT, ctypes.c_void_p(offset))

        lamps = getattr(view, 'lighting', None)
        through_glass = bool(lamps and any(x.selected for x in lamps.overlay))
        for _, i, offset, count, refs, _ in draws:
            hit = offset in selected
            if hit != last_mark:
                gl.glUniform2f(self.mark, float(hit), 0.)
                last_mark = hit
            coverage = renderer.mask_coverage(view, mode, i, refs, through_glass and not hit and offset not in self.ranges)
            draw(offset, count, coverage)
            if hit and wire:
                lines.append((offset, count, coverage))
            elif not hit and offset in self.ranges:
                partial.extend((start, size, coverage) for start, size in self.ranges[offset])

        gl.glDepthMask(False)
        if partial:
            gl.glDepthFunc(gl.GL_EQUAL)
            gl.glUniform2f(self.mark, 1., 0.)
            gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER, self.index_buffer)
            for item in partial:
                draw(*item)
        if not wire:
            return
        gl.glEnable(gl.GL_POLYGON_OFFSET_LINE)
        gl.glPolygonOffset(-.5, -1.)
        gl.glPolygonMode(gl.GL_FRONT_AND_BACK, gl.GL_LINE)
        gl.glDepthFunc(gl.GL_LEQUAL)
        gl.glLineWidth(min(scale, renderer.max_line_width))
        gl.glColorMask(False, False, False, True)
        gl.glUniform2f(self.mark, 0., 1.)
        for buffer, batch in ((self.index_buffer, partial), (renderer.buffers[1], lines)):
            if batch:
                gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER, buffer)
                for item in batch:
                    draw(*item)
