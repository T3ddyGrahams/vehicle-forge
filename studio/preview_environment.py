"""Local linear-light environment maps. No vehicle/project dependencies."""
from dataclasses import dataclass, fields
from functools import lru_cache
import math
from pathlib import Path

import numpy as np
from PIL import Image
from environment_library import PHOTOS

SURFACES = ("Studio floor", "Dry asphalt", "Wet asphalt", "Concrete",
            "Dark road", "Lane markings", "No ground")
# Floor, sun azimuth/elevation, direct light, Kelvin, ambient, environment, EV.
PRESETS = {
    "Photo Studio": (0, 38, 48, 1.15, 6000, .78, 1., 0.),
    "Outdoor Daylight": (3, 125, 53, 3.4, 5700, .68, 1., -.35),
    "Overcast": (3, 20, 42, .32, 7100, .95, .95, 0.),
    "Sunset": (1, 138, 12, 2.45, 3200, .32, .85, 0.),
    "Night": (4, 55, 37, .14, 8600, .082, .53, .85),
    "Road": (5, 65, 27, 1.7, 5200, .58, .92, 0.),
    "GTA VI · approximation": (1, 110, 30, 2.8, 4600, .6, 1., -.2),
    "Service garage": (3, 38, 40, .78, 5300, .74, 1., 0.),
    "Neutral studio": (0, 40, 54, .7, 6500, .86, 1., 0.),
    "Soft studio": (0, 38, 48, 1.15, 6000, .78, 1., 0.),
    **{name: asset.settings for name,asset in PHOTOS.items()},
    "Custom HDRI": (0, 35, 40, .1, 6500, .7, 1., 0.),
}


def srgb_linear(value):
    v=np.asarray(value,dtype="f")
    return np.where(v<=.04045, v/12.92, ((v+.055)/1.055)**2.4)


def kelvin(k):
    t=max(10.,min(150.,k/100.))
    rgb=(255 if t<=66 else 329.698*(t-60)**-.1332,
         99.471*math.log(t)-161.12 if t<=66 else 288.122*(t-60)**-.07551,
         255 if t>=66 else 0 if t<=19 else 138.518*math.log(t-10)-305.045)
    return srgb_linear(np.clip(rgb,0.,255.)/255.)


@dataclass
class World:
    preset: str = "Photo Studio"
    ground: int = 0
    azimuth: float = 38.
    elevation: float = 48.
    direct: float = 1.15
    temperature: float = 6000.
    tint: str = "#ffffff"
    ambient: float = .78
    intensity: float = 1.
    exposure: float = 0.
    rotation: float = 0.
    reflections: float = 1.
    background: float = 1.
    backdrop: bool = True
    shadow: float = .8
    softness: float = .45
    wet: float = 0.
    rough: float = .44
    ground_light: float = 1.
    ground_reflection: float = 1.
    height: float = 0.
    markings: bool = False
    indicator: bool = False
    quality: int = 1
    shadows: bool = True
    ao: bool = True
    filtering: bool = True
    extra: bool = True
    bloom: bool = False
    glossy: bool = True
    custom: str = ""

    def surface(self,index):
        self.ground=index
        self.rough=(.44,.84,.29,.72,.76,.8,.44)[index]
        self.wet=.88 if index==2 else 0.
        self.markings=index==5

    def choose(self, name):
        self.preset=name
        (ground,self.azimuth,self.elevation,self.direct,self.temperature,
         self.ambient,self.intensity,self.exposure)=PRESETS[name]
        self.surface(ground)
        self.rotation=self.height=0.
        if name in PHOTOS:
            # Frame the open part of each photograph. A directional key and
            # its captured sun start aligned, but can be edited independently.
            self.rotation = PHOTOS[name].rotation
            self.azimuth = (self.azimuth + self.rotation + 180.) % 360. - 180.
        self.background=self.reflections=self.ground_light=self.ground_reflection=1.
        self.tint="#ffffff"
        self.shadow,self.softness=(.42,.9) if name=="Overcast" else (.8,.45)

    def sun(self):
        a,b=math.radians(self.azimuth),math.radians(self.elevation)
        return (math.sin(a)*math.cos(b),math.sin(b),math.cos(a)*math.cos(b))

    def sunlight(self):
        rgb=[int(self.tint[i:i+2],16)/255 for i in (1,3,5)]
        return kelvin(self.temperature)*srgb_linear(rgb)*self.direct

    def load(self, values):
        import re
        # A partial preference set inherits that environment's coherent
        # light rig. Explicit exposure, sun and ground values still win.
        preset=values.get("preset")
        if isinstance(preset,str) and preset in PRESETS:
            self.choose(preset)
        for field in fields(self):
            value=values.get(field.name)
            if type(field.default) is float and type(value) is int:
                value=float(value)
            if type(value) is not type(field.default):
                continue
            if isinstance(value,(int,float)) and not math.isfinite(value):
                continue
            setattr(self,field.name,value)
        if self.preset not in PRESETS or (self.preset=="Custom HDRI" and not self.custom):
            self.choose("Photo Studio")
        if not 0<=self.ground<len(SURFACES):self.surface(0)
        if not 0<=self.quality<=2:self.quality=1
        if not re.fullmatch("#[0-9A-Fa-f]{6}",self.tint):self.tint="#ffffff"
        self.exposure=max(-5.,min(5.,self.exposure))


def _hdr(path):
    """Radiance RGBE scanlines, -Y +X. Reject malformed or excessive inputs."""
    with path.open("rb") as stream:
        if stream.readline(128).strip() not in (b"#?RADIANCE",b"#?RGBE"):
            raise ValueError("Choose a Radiance RGBE image.")
        for _ in range(128):
            if not stream.readline(1024).strip():break
        ys,h,xs,w=stream.readline(100).split()
        h,w=int(h),int(w)
        if (ys,xs)!=(b"-Y",b"+X") or not (1<=w<=16384 and 1<=h<=8192 and w*h<=34000000):
            raise ValueError("Expected a -Y +X panorama up to 34 megapixels.")
        step=max(1,(w+4095)//4096)
        if w==6*h:
            if h>1024:raise ValueError("Choose an HDR cube strip up to 1024 pixels per face.")
            step=2 if h>512 and not h%2 else 1
        out=np.empty(((h+step-1)//step,(w+step-1)//step,4),np.uint8)
        row=np.empty((w,4),np.uint8)
        for y in range(h):
            head=stream.read(4)
            if head==b"\x02\x02"+w.to_bytes(2,"big") and w>=8:
                for chan in range(4):
                    i=0
                    while i<w:
                        count=int.from_bytes(stream.read(1),"big")
                        n=count-128 if count>128 else count
                        if not n or i+n>w:raise ValueError("Invalid HDR scanline.")
                        if count>128:
                            byte=stream.read(1)
                            if not byte:raise ValueError("Incomplete HDR run.")
                            row[i:i+n,chan]=byte[0]
                        else:
                            chunk=stream.read(n)
                            if len(chunk)!=n:raise ValueError("Incomplete HDR scanline.")
                            row[i:i+n,chan]=np.frombuffer(chunk,"u1")
                        i+=n
            else:
                row[:]=np.frombuffer(head+stream.read(4*w-4),"u1").reshape(w,4)
            if y%step==0:out[y//step]=row[::step]
        return np.ldexp(out[:,:,:3].astype("f"),out[:,:,3:4].astype("i")-136).clip(0,60000)


def directions(width):
    a,b=np.meshgrid(np.linspace(-np.pi,np.pi,width,endpoint=False,dtype="f"),
                    np.linspace(np.pi/2,-np.pi/2,width//2,dtype="f"))
    return np.sin(a)*np.cos(b),np.sin(b),np.cos(a)*np.cos(b)


def local_map(path):
    path=Path(path)
    if path.stat().st_size>256*1024**2:raise ValueError("Environment exceeds 256 MiB.")
    if path.suffix.casefold()==".hdr":
        pixels=_hdr(path)
    elif path.suffix.casefold()==".exr":
        from preview_exr import read_exr
        pixels=read_exr(path)
    else:
        with Image.open(path) as im:
            if im.width*im.height>64000000:raise ValueError("Environment exceeds 64 megapixels.")
            if im.width==im.height*6 and im.width>3072:im=im.resize((3072,512),Image.Resampling.LANCZOS)
            else:im.thumbnail((3072,1536))
            pixels=srgb_linear(np.asarray(im.convert("RGB"),"f")/255.)
    h,w=pixels.shape[:2]
    if w!=6*h and abs(w-2*h)<=2:return pixels
    if w!=6*h:raise ValueError("Choose a 2:1 panorama or a 6:1 cube strip (+X −X +Y −Y +Z −Z).")
    x,y,z=directions(min(2048,h*4))
    major=np.argmax(np.abs([x,y,z]),axis=0)
    out=np.zeros((*x.shape,3),"f")
    for face,(ax,u,v) in enumerate(((x,-z,-y),(-x,z,-y),(y,x,z),(-y,x,-z),(z,x,-y),(-z,-x,-y))):
        mask=(major==face//2)&(ax>0)
        def coord(d):
            return ((d[mask]/ax[mask]+1)*(.5*(h-1))).round().astype(int)
        out[mask]=pixels[coord(v),face*h+coord(u)]
    return out


@lru_cache(maxsize=2)
def panorama(name,path="",stamp=0):
    if name=="Custom HDRI" or name in PHOTOS and path:
        return np.ascontiguousarray(local_map(path))
    # Offline low-resolution substitutes never download or change the selection.
    name={"Night city":"Night","Urban street":"Overcast","Blue hour":"Night",
          "Canal sunset":"Sunset","Sunny avenue":"Outdoor Daylight"}.get(name,name)
    x,y,z=directions(768)
    def mix(a,b,t):
        return np.asarray(a,"f")+(np.asarray(b,"f")-np.asarray(a,"f"))*np.clip(t,0,1)[...,None]
    if name in ("Photo Studio","Soft studio","Service garage","Neutral studio"):
        radiance=mix((.17,.19,.22),(.64,.69,.78),y*.74+.48)
        radiance*=1.-.78*np.exp(-((y-.06)/.13)**2)[...,None]
        # Long diffusers and vertical bounce cards in world space.
        soft=np.exp(-((y-.76)/.065)**4)*np.exp(-(x/.54)**8)
        side=np.exp(-((np.abs(z)-.31)/.08)**6)*np.exp(-((y-.28)/.49)**6)
        top=np.exp(-((y-.35)/.035)**4)*np.exp(-(x/.68)**8)
        return np.asarray(radiance+(soft*4.+side*2.7+top*3.1)[...,None],"f")
    sky,horizon,land={
        "Overcast":((.54,.66,.85),(.91,.97,1.),(.17,.18,.19)),
        "Sunset":((.12,.21,.53),(1.6,.64,.26),(.08,.055,.05)),
        "Night":((.009,.017,.05),(.068,.102,.22),(.009,.011,.02)),
        "Road":((.2,.39,.66),(.98,.94,.87),(.105,.108,.12)),
        "GTA VI · approximation":((.08,.38,.72),(1.3,1.08,.85),(.13,.14,.12))
    }.get(name,((.19,.44,.92),(1.28,1.38,1.45),(.16,.18,.14)))
    clouds=np.sin(x*11+y*15+np.sin(9*z))*np.cos(z*17+x*4)*np.sin(x*21-z*13)
    colour=mix(horizon,sky,np.sqrt(np.clip(y,0,1))+.1*clouds)
    ridge=.016+.017*np.sin(x*9+z*2)+.012*np.cos(z*24-x*13)+clouds*.01
    # Blend several distant silhouettes to avoid quantising the horizon to sky texels.
    horizon_mix=np.clip(.5+(y-ridge)*13.,0.,1.)
    env=mix(mix(land,np.array(land)*.38,y*8+1),colour,horizon_mix*horizon_mix*(3.-2.*horizon_mix))
    if name=="Night":
        # Roadside light banks and a broad overhead canopy. Put the sources
        # in the linear HDR sky so the diffuse probe and rough reflections
        # receive the same light. Preserve the dark sky and the user's EV.
        overhead=np.exp(-((y-.72)/.115)**4)*np.exp(-(z/.66)**6)
        lamps=np.exp(-((y-.29)/.085)**4)*np.exp(-((np.abs(z)-.44)/.19)**4)
        env+=overhead[...,None]*[1.65,1.87,2.1]+lamps[...,None]*[1.2,1.08,.94]
        # Distant lights, above the road, are reflected by the water film.
        lights=np.maximum(0.,np.cos(x*50+z*32))**52
        env+=np.exp(-((y-.067)/.011)**2)[...,None]*lights[...,None]*[1.4,.85,.39]
        rng=np.random.default_rng(815)
        stars=(rng.random(y.shape)>.998)*(y>.14)*rng.random(y.shape)*.74
        env+=stars[...,None]
    return np.asarray(env,"f")
