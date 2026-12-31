"""Shared environment and lamp uniforms for the ground and vehicle shaders."""
from dataclasses import replace
import math
from pathlib import Path

import numpy as np
from OpenGL import GL as g
from OpenGL.GL.shaders import compileShader, compileProgram
from PySide6.QtGui import QMatrix4x4, QVector3D

from preview_environment import panorama
from environment_library import PHOTOS
from studio_environment import ROOMS, LightStage
from preview_shaders import WORLD_VERTEX, WORLD_FRAGMENT
from preview_shadows import Atlas
from preview_mirror import FloorMirror
from preview_irradiance import probe


def geometry(view, bounds):
    low, high = bounds
    span = getattr(view, "source_bounds", None)
    units = 3.1 / max(.001, max(span[1]-span[0])) if span is not None and len(span)==2 else .65
    height = low[1]
    forward = (1.,0.) if high[0]-low[0] > high[2]-low[2] else (0.,-1.)
    hubs = {}
    visible_hubs = {}
    for corner, part in zip(getattr(view.parts, "wheels", ()), view.parts):
        if corner:
            hubs.setdefault(corner, []).append(part[2])
            if part[0] not in getattr(view,'hidden',()):
                visible_hubs.setdefault(corner, []).append(part[2])
    if hubs:
        height = min(float(v[:,1].min()) for group in hubs.values() for v in group)
        centers = {k:(np.min([v.min(0) for v in vs],0)+np.max([v.max(0) for v in vs],0))*.5
                   for k,vs in hubs.items()}
        for left,right in (("lf","lr"),("rf","rr"),("fl","rl"),("fr","rr")):
            if left in centers and right in centers:
                vec = (centers[left]-centers[right])[[0,2]]
                if np.linalg.norm(vec)>.01:
                    forward = vec/np.linalg.norm(vec)
                    break
    # Use the lower arc for wheel contact. This follows real tyre width,
    # including asymmetric vehicles. Suspended or hidden wheels do not cast
    # a hard contact onto the floor under an unrelated part.
    contacts=[]
    for group in visible_hubs.values():
        top=max(float(v[:,1].max()) for v in group)
        base=min(float(v[:,1].min()) for v in group)
        diameter=top-base
        if diameter<=.001 or base-height>.06*diameter:continue
        samples=np.concatenate([v[v[:,1]<=base+diameter*.076,::2] for v in group])
        if not len(samples):continue
        lo=samples.min(0)
        hi=samples.max(0)
        radius=np.clip((hi-lo)*.62,diameter*.12,diameter*.56)
        contacts.append((*((lo+hi)*.5),*radius))
    return height,units,forward,(high-low)*.5,(low+high)[[0,2]]*.5,np.asarray(contacts[:8],"f")


def upload(data, hdr):
    handle=int(g.glGenTextures(1))
    g.glBindTexture(g.GL_TEXTURE_2D,handle)
    try:
        g.glTexParameteri(g.GL_TEXTURE_2D,g.GL_TEXTURE_MIN_FILTER,g.GL_LINEAR_MIPMAP_LINEAR)
        g.glTexParameteri(g.GL_TEXTURE_2D,g.GL_TEXTURE_MAG_FILTER,g.GL_LINEAR)
        if hdr:
            g.glTexParameteri(g.GL_TEXTURE_2D,g.GL_TEXTURE_WRAP_T,g.GL_CLAMP_TO_EDGE)
        g.glTexImage2D(g.GL_TEXTURE_2D,0,g.GL_RGB16F if hdr else g.GL_RGBA8,
                       data.shape[1],data.shape[0],0,g.GL_RGB if hdr else g.GL_RGBA,
                       g.GL_FLOAT if hdr else g.GL_UNSIGNED_BYTE,data)
        g.glGenerateMipmap(g.GL_TEXTURE_2D)
    except Exception:
        g.glDeleteTextures([handle])
        raise
    return handle


class Environment:
    def __init__(self):
        self.program=compileProgram(compileShader(WORLD_VERTEX,g.GL_VERTEX_SHADER),
                                    compileShader(WORLD_FRAGMENT,g.GL_FRAGMENT_SHADER))
        self.atlas=Atlas()
        self.stage=LightStage()
        self.mirror=FloorMirror()
        self.maps={}
        self.map_info={}
        self.locations={}
        self.terrain=None
        noise=np.random.default_rng(815).integers(0,256,(512,512,4),dtype=np.uint8)
        # Low-frequency wet patches, high-frequency aggregate.
        from PIL import Image
        tile=Image.fromarray(noise[:26,:26,3])
        noise[:,:,3]=np.asarray(tile.resize((512,512), Image.Resampling.BICUBIC))
        self.grain=upload(noise,False)
        g.glBindTexture(g.GL_TEXTURE_2D,0)

    def destroy(self):
        self.atlas.destroy()
        g.glDeleteTextures([self.grain,*self.maps.values()])
        self.maps.clear()
        self.map_info.clear()
        self.stage.destroy()
        self.mirror.destroy()
        g.glDeleteProgram(self.program)

    def loc(self,name):
        if name not in self.locations:
            self.locations[name]=g.glGetUniformLocation(self.program,name)
        return self.locations[name]

    def texture(self,view,w):
        path=w.custom if w.preset=="Custom HDRI" else ""
        stage=ROOMS.get(w.preset,0)
        high_res = bool(path) or w.preset in PHOTOS
        width=(1024,2048,3072)[w.quality] if stage else (1024,2048,4096)[w.quality] if high_res else 0
        def put(key,handle,room,actual_width):
            # Keep at most three maps and roughly one 4K HDR target with
            # mipmaps in total. Large panoramas evict less recent textures.
            while self.maps and (len(self.maps)>=3 or
                  sum(info[1]**2 for info in self.map_info.values())+actual_width**2>4096**2):
                drop=next(iter(self.maps))
                g.glDeleteTextures([self.maps.pop(drop)])
                self.map_info.pop(drop)
            self.maps[key]=handle
            self.map_info[key]=(room,actual_width,probe(handle,actual_width))
        try:
            if w.preset in PHOTOS:
                from environment_library import cached
                from project import HOME
                photo = getattr(w,"_photo",None)
                if not photo or photo[0] != w.preset:
                    try:
                        file = cached(HOME, PHOTOS[w.preset])
                    except (ValueError,OSError) as exc:
                        view.warn("Could not verify the HDR map. "+str(exc))
                        file = None
                    if not file:
                        view.warn("Offline preview. Select the environment again to retrieve the HDR map.")
                    w._photo = photo = w.preset, str(file) if file else ""
                path = photo[1]
            key=(w.preset,path,Path(path).stat().st_mtime_ns if path else 0,width)
            if key not in self.maps:
                handle=self.stage.render(view,self.grain,stage,width)
                if handle:put(key,handle,stage,width)
                else:
                    data=panorama(*key[:3])
                    if high_res and data.shape[1] > width:
                        from PIL import Image
                        dims = (width, width//2)
                        data=np.stack([np.asarray(Image.fromarray(data[:,:,i]).resize(dims,Image.Resampling.BOX))
                                       for i in range(3)],axis=2)
                    put(key,upload(np.ascontiguousarray(data,"f"),True),0,data.shape[1])
        except (ValueError,OSError,OverflowError) as exc:
            view.warn("Environment unavailable. Using the soft studio. "+str(exc))
            key=("Soft studio","",0,0)
            if key not in self.maps:
                data=panorama(*key[:3])
                put(key,upload(np.ascontiguousarray(data,"f"),True),0,data.shape[1])
        # Refresh recency for the bounded texture and irradiance cache.
        self.maps[key] = self.maps.pop(key)
        self.map_key=key
        self.room,self.width,self.irradiance=self.map_info[key]
        return self.maps[key]

    def render(self,view,renderer,opaque):
        w=view.world
        if getattr(view,"night",False) and w.preset!="Night":
            w=replace(w,preset="Night",direct=.1,ambient=.065,intensity=.38)
        sun=w.sun()
        sim=getattr(view,"simulator",None)
        active=sim.lights if sim and sim.enabled and view.emissive else ()
        lights=sorted(active,key=lambda b:b.kind not in ("low","high","fog"))[:(4,8,16)[w.quality] if w.extra else 2]
        matrices=self.atlas.refresh(view,renderer,sun,lights,opaque)
        overhead=self.atlas.overhead if matrices else -1
        for i in (8,9,10):
            g.glActiveTexture(g.GL_TEXTURE0+i)
            handle=self.texture(view,w) if i==8 else self.atlas.depth if i==9 else self.grain
            g.glBindTexture(g.GL_TEXTURE_2D,handle)
        g.glActiveTexture(g.GL_TEXTURE0)
        rot=QMatrix4x4()
        rot.rotate(-view.yaw,0,1,0)
        rot.rotate(-view.pitch,1,0,0)
        x,y=getattr(view,"pan",(0,0))
        eye=rot.map(QVector3D(-x,-y,6)).toTuple()
        axis=rot.map(QVector3D(0,0,1)).toTuple()
        cabin=getattr(view,"cabin_camera",None)
        if cabin:eye,axis=cabin.eye,cabin.axis
        view.preview_eye=eye
        hidden=frozenset(getattr(view,'hidden',()))
        if self.terrain is None or self.terrain_hidden!=hidden:
            self.terrain=geometry(view,renderer.bounds)
            self.terrain_hidden=hidden
        h,units,forward,footprint,center,contacts=self.terrain
        height=h+w.height*units*.01
        beams={}
        if lights:
            beams={"beamPos":[(*b.position,b.range) for b in lights],
                   "beamDir":[(*b.direction,b.outer) for b in lights],
                   "beamEnergy":[(*b.color,b.intensity) for b in lights],
                   "beamProfile":[(b.inner,b.falloff,b.kind=="low",i+1 if i+1<len(matrices) and i+1!=overhead else -1)
                                  for i,b in enumerate(lights)]}
            beams={key:np.asarray(value,"f") for key,value in beams.items()}
        def bind(program,loc):
            g.glUseProgram(program)
            g.glUniform2f(loc("skyInfo"),float(self.width),float(self.room))
            g.glUniform1f(loc("height"),height)
            g.glUniform1i(loc("overhead"),overhead)
            g.glUniform1i(loc("useProbe"),self.irradiance is not None)
            if self.irradiance is not None:
                g.glUniform3fv(loc("coeff[0]"),9,self.irradiance)
            for name,val in dict(sky=8,depthAtlas=9,quality=w.quality,perspective=bool(cabin) or getattr(view,"perspective",False),
                                 glossy=w.glossy,filterSky=w.filtering,useAO=w.ao,glowHalo=w.bloom,
                                 beamCount=len(lights),useShadow=bool(matrices)).items():
                g.glUniform1i(loc(name),val)
            for name,val in dict(angle=math.radians(w.rotation),ambient=w.ambient,strength=w.intensity,
                                 reflection=w.reflections,exposure=w.exposure,shadows=w.shadow if w.shadows else 0.,
                                 softness=w.softness,texel=1./max(1,self.atlas.size)).items():
                g.glUniform1f(loc(name),val)
            for name,val in dict(sun=sun,sunlight=w.sunlight(),eyePoint=eye,eyeAxis=axis).items():
                g.glUniform3f(loc(name),*val)
            for name,val in beams.items():
                g.glUniform4fv(loc(name+"[0]"),len(lights),val)
            if matrices:
                g.glUniformMatrix4fv(loc("shadowVP[0]"),len(matrices),False,np.asarray(matrices,"f"))
        mirror=0 if cabin else self.mirror.render(view,renderer,opaque,w,bind,eye,axis,height)
        g.glActiveTexture(g.GL_TEXTURE0+11)
        g.glBindTexture(g.GL_TEXTURE_2D,mirror)
        g.glActiveTexture(g.GL_TEXTURE0)
        bind(self.program,self.loc)
        for name,val in dict(groundMirror=11,hasMirror=bool(mirror),grain=10,studio=w.preset in (*ROOMS,"Soft studio"),stripes=w.markings,
                             photograph=bool(self.map_key[1]),
                             floorKind=w.ground,showSun=w.indicator,backdropVisible=w.backdrop).items():
            g.glUniform1i(self.loc(name),val)
        for name,val in dict(units=units,wet=w.wet,grit=w.rough,
                             floorLight=w.ground_light,floorReflection=w.ground_reflection,
                             background=w.background).items():
            g.glUniform1f(self.loc(name),val)
        g.glUniform1i(self.loc("contacts"),len(contacts))
        if len(contacts):g.glUniform4fv(self.loc("patches[0]"),len(contacts),contacts)
        g.glUniform1f(self.loc("lift"),abs(w.height)*units*.01)
        g.glUniform2f(self.loc("centerXZ"),*center)
        g.glUniform2f(self.loc("forwardDir"),*forward)
        g.glUniform3f(self.loc("footprint"),*footprint)
        scale=view.devicePixelRatioF()
        g.glUniform2f(self.loc("screenSize"),view.width()*scale,view.height()*scale)
        g.glDepthMask(False)
        g.glBegin(g.GL_QUADS)
        for x,y in ((-1,-1),(1,-1),(1,1),(-1,1)):
            g.glVertex2f(x,y)
        g.glEnd()
        g.glDepthMask(True)
        if mirror:
            g.glActiveTexture(g.GL_TEXTURE0+11)
            g.glBindTexture(g.GL_TEXTURE_2D,0)
            g.glActiveTexture(g.GL_TEXTURE0)
        bind(renderer.program,renderer.loc)
