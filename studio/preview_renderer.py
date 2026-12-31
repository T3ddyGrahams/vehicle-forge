"""Interactive material preview. GPU objects belong to one QOpenGLWidget context."""
import ctypes
from io import BytesIO

import numpy as np
from PIL import Image
from OpenGL import GL as g
from OpenGL.error import GLError
from OpenGL.GL.shaders import compileShader, compileProgram

from glb_geometry import entry, local_asset
from material_sources import image_bytes
from preview_shaders import VERTEX, FRAGMENT
from preview_world import Environment
from selection_overlay import SelectionOverlay

SLOTS = ("baseColorTexture", "normalTexture", "metallicRoughnessTexture", "emissiveTexture",
         "occlusionTexture", "specularTexture", "clearcoatTexture", "opacityTexture")
# Position, normal, RGBA, four UV pairs, tangent with sign, four auxiliary UV pairs.
STRIDE = 30
WRAPS = {10497, 33071, 33648}
FILTERS = {9728, 9729, 9984, 9985, 9986, 9987}


def attribute(doc, data, index, count, dims):
    a = entry(doc["accessors"], index)
    view = entry(doc["bufferViews"], a["bufferView"])
    width = {"VEC2":2,"VEC3":3,"VEC4":4}[a["type"]]
    dtype = np.dtype({5121:"u1",5123:"<u2",5126:"<f4"}[a["componentType"]])
    step = view.get("byteStride", width*dtype.itemsize)
    offset = a.get("byteOffset",0)
    start = view.get("byteOffset",0)
    if (width not in dims or count != a["count"] or view["buffer"] != 0
            or min(start,offset)<0 or step<width*dtype.itemsize or a.get("sparse")
            or offset+(count-1)*step+width*dtype.itemsize>view["byteLength"]):
        raise ValueError("invalid vertex stream")
    values = np.ndarray((count,width), dtype, data, start+offset,
                        strides=(step,dtype.itemsize)).astype("f")
    if dtype.kind=="u" and a.get("normalized"):
        values /= np.iinfo(dtype).max
    if not np.isfinite(values).all():
        raise ValueError("non-finite vertex data")
    return values


def coords(doc, data, attrs, ref, count):
    transform = ref.get("extensions",{}).get("KHR_texture_transform",{})
    channel = transform.get("texCoord",ref.get("texCoord",0))
    key = "TEXCOORD_"+str(channel)
    if key not in attrs:
        raise ValueError("missing "+key)
    uv = attribute(doc,data,attrs[key],count,(2,))
    if transform:
        theta = transform.get("rotation",0)
        c,s = np.cos(theta),np.sin(theta)
        uv *= transform.get("scale",(1,1))
        uv = uv @ np.array([[c,s],[-s,c]],"f")
        uv += transform.get("offset",(0,0))
    return uv


def decode(source, doc, data, image, limit, *, signal=None):
    from source_livery import PrintImage, render
    if isinstance(image, PrintImage):
        return render(source, doc, data, image, limit).convert("RGBA")
    payload, ext = image_bytes(source,doc,data,image)
    if ext=="ktx2":
        raise ValueError("KTX2 preview unavailable. Supply PNG or JPEG")
    with Image.open(BytesIO(payload)) as pixels:
        if signal is not None:
            from signal_lamps import signal_mask
            # A nonlinear response must be applied before mip generation.
            mask = signal_mask(pixels, payload, signal.removeprefix("signal:"))
            mask.thumbnail((limit,limit), Image.Resampling.LANCZOS)
            return mask
        pixels.thumbnail((limit,limit), Image.Resampling.LANCZOS)
        # glTF uses top-left UV origin. Upload the first row as v=0.
        return pixels.convert("RGBA")


def active_surface(material, row):
    """Lamp and glass templates use the packed PBR map even on former GTA trim."""
    return {} if row.get("role") in ("light", "glass") else material.get("_gtaSurface", {})


def appearance(row, edit):
    metal = row.get("metallic",0.)
    rough = row.get("roughness",.65)
    coat = row.get("coat",0.)
    if "explicit role override" in row.get("notes",()) and not row.get("paintFinish",{}).get("mapped"):
        role = row.get("role","")
        if "clearcoatFactor" not in edit and role in ("paint","metallic_paint","clearcoat"):
            coat=1.
    return metal,rough,coat


def paint_response(row, material):
    """Use the same finish controls as the native bake. Non-paint stays neutral."""
    profile = row.get("paintFinish", {})
    if profile.get("mapped"):
        return (profile["reflectionFactor"], profile["fresnelFactor"],
                float("inkChannels" in profile), profile["clearcoatRoughnessFactor"])
    coat = material.get("extensions", {}).get("KHR_materials_clearcoat", {})
    return 1., 1., 0., coat.get("clearcoatRoughnessFactor", .16)


def glass_preview(row, material, edit):
    return "alphaMode" not in edit and row.get("role")=="glass" and (
        "explicit role override" in row.get("notes",())
        or material.get("extensions",{}).get("KHR_materials_transmission",{}).get("transmissionFactor",0)>0)


def signal_inputs(view, draws, surfaces):
    """A colour atlas can have additional neutral variants on selected regions."""
    for part in surfaces or ():
        mask = getattr(part, "mask", None)
        if not isinstance(mask, str) or not mask.startswith("signal:"):
            continue
        try:
            ref = draws[part.index][4][3]
            tex = entry(view.doc["textures"], ref["index"])
            yield tex["source"], mask, tex.get("sampler")
        except (TypeError, ValueError, IndexError, KeyError):
            continue  # bind_materials reports unavailable UVs and textures.


def texture_limit(view, draws, maximum):
    """Make space for *all* currently sampled inputs before the first upload.

    Use embedded PNG dimensions without decoding any inactive kit variants.
    Reserve a square for unknown formats. Only the viewport is downsampled.
    """
    import struct
    from source_livery import PrintImage
    doc = view.doc
    sizes = {}
    for _, _, _, _, refs, _ in draws:
        for i, ref in enumerate(refs):
            if not ref:
                continue
            try:
                tex = entry(doc["textures"], ref["index"])
                key = tex["source"], i in (0,3), tex.get("sampler")
                if key in sizes:
                    continue
                image = entry(doc["images"], tex["source"])
                if isinstance(image, PrintImage):
                    layer = entry(doc["textures"], image.layer["index"])
                    image = entry(doc["images"], layer["source"])
                sizes[key] = maximum
                if "bufferView" in image:
                    record = entry(doc["bufferViews"], image["bufferView"])
                    at = record.get("byteOffset", 0)
                    prefix = view.blob[at:at+24]
                    if bytes(prefix[:8]) == b"\x89PNG\r\n\x1a\n" and len(prefix) == 24:
                        sizes[key] = max(struct.unpack_from(">II", prefix, 16))
            except (TypeError, ValueError, IndexError, KeyError):
                continue  # texture() reports malformed inputs with material context
    sim = getattr(view,"simulator",None)
    if sim and sim.enabled and view.emissive:
        for index, mask, sampler in signal_inputs(view, draws, sim.surfaces):
            sizes[index, mask, sampler] = sizes.get((index, True, sampler), maximum)
    while maximum > 16 and sum(min(s, maximum)**2 for s in sizes.values()) * 6 > (512<<20):
        maximum = max(16, maximum * 7 // 8)
    return maximum


class Preview:
    stride = STRIDE*4

    def __init__(self):
        self.bound = None
        self.program = compileProgram(compileShader(VERTEX,g.GL_VERTEX_SHADER),
                                      compileShader(FRAGMENT,g.GL_FRAGMENT_SHADER))
        self.locations = {}
        self.textures = {}
        self.buffers = []
        self.draws = []
        self.bases = []
        self.overlay = SelectionOverlay()
        self.environment = Environment()
        self.figures = None
        self.max_line_width = float(g.glGetFloatv(g.GL_ALIASED_LINE_WIDTH_RANGE)[1])
        self.parts = self.document = None
        self.limit = min(4096, int(g.glGetIntegerv(g.GL_MAX_TEXTURE_SIZE)))
        self.batch_limit = self.limit
        self.bytes = 0
        self.external = {}
        self.sizes = {}
        self.uploads = 0
        g.glUseProgram(self.program)
        for i,name in enumerate(("albedoMap","normalMap","packedMap","glowMap",
                                 "aoMap","specMap","coatMap","opacityMap")):
            g.glUniform1i(self.loc(name),i)
        g.glUseProgram(0)

    def loc(self,name):
        if name not in self.locations:
            self.locations[name] = g.glGetUniformLocation(self.program,name)
        return self.locations[name]

    def clear_geometry(self):
        self.environment.terrain = self.environment.atlas.key = self.environment.mirror.key = None
        if self.buffers:
            g.glDeleteBuffers(len(self.buffers),self.buffers)
        self.buffers = []
        self.draws.clear()
        self.bases.clear()
        self.overlay.set_islands(None, (), ())
        self.parts = self.bound = self.lamp_surfaces = None

    def can_reuse_textures(self, view, source, doc, blob):
        """Keep a single upload set only for an identical self-contained source."""
        if (self.document is not view.doc or not view.doc or view.source!=source
                or self.external or view.dirty_images or not self.textures
                or not all(self.textures.values()) or any(k[0]<0 for k in self.textures)):
            return False
        # A generated livery can depend on assets outside this document.
        if any(type(im) is not dict or (im.get("uri") and not im["uri"].startswith("data:"))
               for im in doc.get("images",())):
            return False
        if any(view.doc.get(key)!=doc.get(key) for key in
               ("images","bufferViews","samplers","textures")):
            return False
        # The URI and buffer offsets alone do not identify the image data.
        # Compare actual source bytes in bounded slices, never paths or mtimes.
        old,new=memoryview(view.blob),memoryview(blob)
        chunk=1<<20
        return (old.readonly and new.readonly and len(old)==len(new) and
                all(bytes(old[i:i+chunk])==bytes(new[i:i+chunk]) for i in range(0,len(old),chunk)))

    def clear_textures(self):
        handles = [t for t in self.textures.values() if t]
        if handles:
            g.glDeleteTextures(handles)
        self.external.clear()
        self.sizes.clear()
        self.textures.clear()
        self.bytes = 0
        self.document = self.bound = None
        self.handles = {}

    def invalidate(self, paths):
        for path in paths:
            for key in self.external.pop(path, ()):
                handle = self.textures.pop(key,0)
                if handle:
                    g.glDeleteTextures([handle])
                    self.bytes -= self.sizes.pop(key)
        self.bound = None

    def destroy(self):
        self.clear_geometry()
        self.clear_textures()
        self.overlay.destroy()
        if self.figures:self.figures.destroy()
        self.environment.destroy()
        g.glDeleteProgram(self.program)

    def texture(self, view, ref, color, embedded=None, *, signal=None):
        doc = view.doc
        tex = {"source":-1} if embedded else entry(doc["textures"],ref["index"])
        image = {"uri":embedded} if embedded else entry(doc["images"],tex["source"])
        sampler = entry(doc["samplers"],tex["sampler"]) if "sampler" in tex else {}
        params = (sampler.get("wrapS",10497), sampler.get("wrapT",10497),
                  sampler.get("minFilter",9987),sampler.get("magFilter",9729))
        if params[0] not in WRAPS or params[1] not in WRAPS or params[2] not in FILTERS or params[3] not in (9728,9729):
            raise ValueError("invalid sampler")
        # A single RGB atlas can drive both authored colour and a native
        # switch. Keep those uploads separate and retain sampler identity.
        key = (tex["source"],signal or color,params,image.get("uri"),image.get("bufferView"))
        if key in self.textures:
            return self.textures[key]
        self.textures[key] = 0
        uri = image.get("uri","")
        if uri and not uri.startswith("data:"):
            path = str(local_asset(view.source.parent,uri))
            self.external.setdefault(path,set()).add(key)
            if path not in view.watcher.files():
                view.watcher.addPath(path)
        # Bound decoded preview storage including mipmaps, independently of export.
        remaining = (512<<20)-self.bytes
        size = min(self.batch_limit,int((remaining//6)**.5))
        if size<16:
            raise ValueError("preview texture budget reached")
        img = decode(view.source,doc,view.blob,image,size,signal=signal)
        handle = int(g.glGenTextures(1))
        try:
            g.glBindTexture(g.GL_TEXTURE_2D,handle)
            for pname,value in zip((g.GL_TEXTURE_WRAP_S,g.GL_TEXTURE_WRAP_T,
                                    g.GL_TEXTURE_MIN_FILTER,g.GL_TEXTURE_MAG_FILTER),params):
                g.glTexParameteri(g.GL_TEXTURE_2D,pname,value)
            g.glTexImage2D(g.GL_TEXTURE_2D,0,g.GL_SRGB8_ALPHA8 if color else g.GL_RGBA8,
                           img.width,img.height,0,g.GL_RGBA,g.GL_UNSIGNED_BYTE,img.tobytes())
            if params[2]>=9984:
                g.glGenerateMipmap(g.GL_TEXTURE_2D)
        except Exception:
            g.glDeleteTextures([handle])
            raise
        self.sizes[key] = img.width*img.height*6
        self.bytes += self.sizes[key]
        self.uploads += 1
        self.textures[key] = handle
        return handle

    def _vertex_stream(self,view,k):
        _,idx,v,n,_ = view.parts[k]
        stream = np.zeros((len(v),STRIDE),"f")
        stream[:,:3],stream[:,3:6],stream[:,6:10] = v,n,1.
        masks = [None]*len(SLOTS)
        if getattr(view.parts,"source",None) and view.doc:
            attrs,matrix = view.parts.source[k]
            transform = getattr(view.parts,"tangent_transforms",{}).get(k)
            masks = self.fill(view,stream,attrs,matrix,idx,transform)
            if "TANGENT" in attrs:
                for ids,turn in getattr(view.parts,"pose_turns",{}).get(k,{}).values():
                    stream[ids,18:21] = stream[ids,18:21] @ turn.T
        return stream,tuple(masks)

    def _update_pose(self,view):
        """Refresh only moving streams. Keep UVs, draw order and texture handles."""
        dirty = getattr(view.parts,"pose_dirty",None)
        if not dirty:
            return
        g.glBindBuffer(g.GL_ARRAY_BUFFER,self.buffers[0])
        try:
            for k in dirty:
                stream,_ = self._vertex_stream(view,k)
                g.glBufferSubData(g.GL_ARRAY_BUFFER,self.bases[k]*STRIDE*4,stream.nbytes,stream)
                xyz = stream[:,:3]
                lo, hi = xyz.min(0), xyz.max(0)
                self.draws[k] = (*self.draws[k][:5],(lo+hi)*.5)
                if hasattr(self, "pick_bounds"):
                    self.pick_bounds[k] = lo, hi
            self.environment.atlas.key = None
            if getattr(self.environment,"mirror",None):self.environment.mirror.key=None
            dirty.clear()
        finally:
            g.glBindBuffer(g.GL_ARRAY_BUFFER,0)

    def prepare(self, view):
        if self.document is not view.doc:
            self.clear_textures()
            self.document = view.doc
        if self.parts is view.parts:
            self._update_pose(view)
            return
        self.clear_geometry()
        if not view.parts:
            return
        self.buffers = list(g.glGenBuffers(2))
        g.glBindBuffer(g.GL_ARRAY_BUFFER,self.buffers[0])
        g.glBindBuffer(g.GL_ELEMENT_ARRAY_BUFFER,self.buffers[1])
        g.glBufferData(g.GL_ARRAY_BUFFER,sum(len(x[2]) for x in view.parts)*STRIDE*4,None,g.GL_STATIC_DRAW)
        g.glBufferData(g.GL_ELEMENT_ARRAY_BUFFER,sum(x[-1].nbytes for x in view.parts),None,g.GL_STATIC_DRAW)
        start = offset = 0
        low,high = np.full(3,np.inf),np.full(3,-np.inf)
        self.pick_bounds = np.empty((len(view.parts),2,3),'f')
        for k,(mesh,idx,v,n,ix) in enumerate(view.parts):
            stream,masks = self._vertex_stream(view,k)
            lo,hi = v.min(0),v.max(0)
            self.pick_bounds[k] = lo,hi
            low,high = np.minimum(low,lo),np.maximum(high,hi)
            self.bases.append(start)
            self.draws.append((mesh,idx,offset,ix.size,tuple(masks),(lo+hi)*.5))
            g.glBufferSubData(g.GL_ARRAY_BUFFER,start*STRIDE*4,stream.nbytes,stream)
            g.glBufferSubData(g.GL_ELEMENT_ARRAY_BUFFER,offset,ix.nbytes,np.ascontiguousarray(ix+start,dtype="u4"))
            offset += ix.nbytes
            start += len(v)
        self.bounds = low,high
        if hasattr(view.parts,"pose_dirty"):
            view.parts.pose_dirty.clear()
        self.parts = view.parts
        g.glBindBuffer(g.GL_ARRAY_BUFFER,0)
        g.glBindBuffer(g.GL_ELEMENT_ARRAY_BUFFER,0)

    def fill(self,view,stream,attrs,matrix,idx,transform=None):
        doc,data = view.doc,view.blob
        mat = doc["materials"][idx] if idx>=0 else {}
        pbr = mat.get("pbrMetallicRoughness",{})
        surface = active_surface(mat, view.rows[idx]) if idx >= 0 else {}
        refs = []
        for i,slot in enumerate(SLOTS):
            ref = (pbr if i in (0,2) else mat).get(slot)
            if i in (5,6):
                extension = "KHR_materials_specular" if i==5 else "KHR_materials_clearcoat"
                ref = mat.get("extensions",{}).get(extension,{}).get(slot)
                if i==5 and surface.get("map"):
                    ref = None
                if i==5 and idx>=0 and "inkChannels" in view.rows[idx].get("paintFinish",{}):
                    # The ink coverage map shares the exact UV transform of
                    # the printed colour. Only use a free specular slot.
                    from paint_finish import ink_layer
                    ref = ink_layer(mat)
            if i==2 and surface.get("map"):
                ref = surface["map"]
            if ref:
                try:
                    start = (10 if i<4 else 14)+i*2
                    stream[:,start:start+2] = coords(doc,data,attrs,ref,len(stream))
                except (KeyError,ValueError,TypeError,IndexError,OverflowError) as exc:
                    view.warn(f"Material {idx} · {slot}: {exc}. Using factors only.")
                    ref = None
            refs.append(ref)
        if not refs[0] and "TEXCOORD_0" in attrs:
            # Custom lamp masks use the compiled primary UV even without a diffuse map.
            primary = next((r for r in (refs[2],refs[3],refs[1]) if r),None)
            if primary:
                start = 10+2*refs.index(primary)
                stream[:,10:12] = stream[:,start:start+2]
            else:
                try:
                    stream[:,10:12] = coords(doc,data,attrs,{},len(stream))
                except (ValueError,TypeError,KeyError,IndexError) as exc:
                    view.warn(f"Material {idx} · primary UV for custom lamp mask: {exc}")
        if "COLOR_0" in attrs:
            try:
                colors = attribute(doc,data,attrs["COLOR_0"],len(stream),(3,4))
                stream[:,6:6+colors.shape[1]] = colors
            except (KeyError,ValueError,TypeError,IndexError) as exc:
                view.warn(f"Material {idx} · vertex colors: {exc}")
        if "TANGENT" in attrs and refs[1] and not refs[1].get("extensions"):
            try:
                t = attribute(doc,data,attrs["TANGENT"],len(stream),(4,))
                stream[:,18:21] = t[:,:3] @ matrix.T
                stream[:,21] = t[:,3]*np.sign(np.linalg.det(matrix))
                if transform is not None:
                    # An in-mesh cabin grip can have a different fit from the
                    # surrounding dashboard. Its fit preserves handedness.
                    members,linear = transform
                    stream[members,18:21] = stream[members,18:21] @ linear.T
            except (KeyError,ValueError,TypeError,IndexError) as exc:
                view.warn(f"Material {idx} · deriving tangents from UVs: {exc}")
        return refs

    def bind_materials(self,view):
        maximum = texture_limit(view, self.draws, self.limit)
        if maximum < getattr(self, "batch_limit", self.limit) and self.textures:
            self.clear_textures()
            self.document = view.doc
        self.batch_limit = maximum
        self.handles = {}
        # Replacing embedded images can reuse a glTF index for a different URI.
        # Release orphans before allocating against the preview texture budget.
        images = view.doc.get("images",[]) if view.doc else []
        for key in list(self.textures):
            idx = key[0]
            if idx<0 or (idx<len(images) and key[3:]==(images[idx].get("uri"),images[idx].get("bufferView"))):
                continue
            handle = self.textures.pop(key)
            if handle:
                g.glDeleteTextures([handle])
                self.bytes -= self.sizes.pop(key)
        g.glActiveTexture(g.GL_TEXTURE0)
        for _,idx,_,_,refs,_ in self.draws:
            key = idx,tuple(bool(x) for x in refs)
            if key in self.handles:
                continue
            handles = [0]*len(SLOTS)
            for i,ref in enumerate(refs):
                if not ref:
                    continue
                try:
                    handles[i] = self.texture(view,ref,i in (0,3))
                except (KeyError,IndexError,ValueError,OSError,TypeError,GLError,Image.DecompressionBombError) as exc:
                    view.warn(f"Material {idx} · {SLOTS[i]}: {exc}. Check the source image. Using factors only.")
            self.handles[key] = handles
        g.glBindTexture(g.GL_TEXTURE_2D,0)
        self.bound = self.parts

    def mask_coverage(self, view, mode, i, refs, through_glass=False):
        # Opaque coverage needs no texture lookup. Masked texels use the same
        # UV, vertex alpha and factor as the material pass. Zero-alpha holes
        # in blended materials must not occlude the selection behind them.
        if mode == 0 and view.doc and i >= 0:
            mat = view.doc["materials"][i]
            alpha = mat.get("alphaMode")
            row = view.rows[i] if i < len(view.rows) else {}
            edit = getattr(view,"edit_config",{}).get("material_edits",{}).get(str(i),{})
            if alpha in ("MASK", "BLEND") or glass_preview(row,mat,edit):
                cutoff = mat.get("alphaCutoff", .5) if alpha == "MASK" else 1.e-6
                if through_glass and alpha != "MASK" and row.get("role") == "glass":
                    # The editor picked an element behind this lens. Test opacity
                    # per pixel, so opaque trim still occludes the selection.
                    cutoff = .98
                handles = self.handles[i, tuple(bool(x) for x in refs)]
                return cutoff, row.get("linear", (1.,1.,1.,1.))[3], handles[0], handles[7], not mat.get("doubleSided",False)
            return -1., 1., 0, 0, not mat.get("doubleSided",False)
        single = (view.doc and 0 <= i < len(view.doc.get("materials", ())) and
                  not view.doc["materials"][i].get("doubleSided", False))
        return -1., 1., 0, 0, bool(single)

    def lighting_pass(self, view, mode, panel, selected, legacy):
        # Preview emission independently from the selection (which may be just
        # one island of a primitive). Both paths share the indexed scene VBO.
        surfaces = panel.overlay if panel else None
        sim = getattr(view,"simulator",None)
        active = sim and sim.enabled and mode==0 and view.emissive
        if active:
            surfaces = sim.combined(surfaces)
        if self.overlay.islands is not surfaces:
            live = {part.mask for part in surfaces or () if isinstance(getattr(part,"mask",None),str)}
            signals = {(idx,mask) for idx,mask,_ in signal_inputs(view,self.draws,surfaces)}
            for key in list(self.textures):
                if ((key[0]==-1 and key[3] not in live)
                        or (isinstance(key[1],str) and key[:2] not in signals)):
                    handle = self.textures.pop(key)
                    if handle:
                        g.glDeleteTextures([handle])
                        self.bytes -= self.sizes.pop(key)
        self.overlay.set_islands(surfaces, self.draws, self.bases)
        if not surfaces:
            return
        preview = mode == 0 and view.emissive and panel and panel.preview.isChecked() and not active
        g.glPolygonMode(g.GL_FRONT_AND_BACK, g.GL_FILL)
        g.glDepthFunc(g.GL_LEQUAL)
        g.glDepthMask(False)
        for part in surfaces:
            mesh, slot, offset, count, refs, _ = self.draws[part.index]
            if mesh in getattr(view, "hidden", ()):
                continue
            if part.selected and part.indices.size == count:
                selected.add(offset)
            simulated = active and not part.selected and any(part.color) and view.emissive
            if not (simulated or preview or (legacy and part.selected)):
                continue
            rgb = part.color if simulated or preview else (.02,.85,.7)
            # Both emission views use the linear HDR pass and its mask.
            # Only the legacy selection colour is already display encoded.
            g.glUniform1i(self.loc("mode"),4 if simulated or preview else 3)
            if simulated or preview:
                mask = getattr(part,"mask",False)
                coverage = 0
                if mask:
                    g.glActiveTexture(g.GL_TEXTURE3)
                    if isinstance(mask,str) and mask.startswith("signal:"):
                        if not refs[3]:
                            continue
                        try:
                            glow = self.texture(view,refs[3],True,signal=mask)
                        except (KeyError,IndexError,ValueError,OSError,TypeError,GLError,Image.DecompressionBombError) as exc:
                            view.warn("Cannot preview the switched lamp mask. "+str(exc))
                            continue
                        coverage = 1
                    elif isinstance(mask,str) and mask not in ("neutral","diffuse"):
                        try:
                            glow = self.texture(view,None,True,mask)
                        except (ValueError,OSError,GLError) as exc:
                            view.warn("Cannot preview the custom emission mask. "+str(exc))
                            continue
                        coverage = 2
                    else:
                        neutral = mask=="neutral"
                        base = neutral or mask=="diffuse"
                        glow = self.handles[slot, tuple(map(bool,refs))][0 if base else 3]
                        coverage = 3 if neutral else 2 if base else 1
                    if not glow:
                        continue
                    g.glBindTexture(g.GL_TEXTURE_2D,glow)
                g.glUniform1i(self.loc("lampMask"),coverage)
            # Match the underlying visible lens, also for coplanar inner faces.
            materials = (getattr(view, "doc", None) or {}).get("materials", ())
            single = 0 <= slot < len(materials) and not materials[slot].get("doubleSided", False)
            (g.glEnable if single else g.glDisable)(g.GL_CULL_FACE)
            g.glUniform4f(self.loc("tint"), *rgb, 1.)
            partial = part.indices.size != count
            buffer = self.overlay.index_buffer if partial else self.buffers[1]
            start = self.overlay.offsets[id(part)] if partial else offset
            g.glBindBuffer(g.GL_ELEMENT_ARRAY_BUFFER, buffer)
            g.glDrawElements(g.GL_TRIANGLES, part.indices.size, g.GL_UNSIGNED_INT, ctypes.c_void_p(start))
        g.glDisable(g.GL_CULL_FACE)
        g.glBindBuffer(g.GL_ELEMENT_ARRAY_BUFFER, self.buffers[1])

    def render(self,view):
        self.prepare(view)
        if not self.draws:
            return
        mode = 2 if getattr(view,"wire",False) else view.shading_mode
        if view.dirty_images:
            self.invalidate(view.dirty_images)
            view.dirty_images.clear()
        sim = getattr(view,"simulator",None)
        surfaces = sim.surfaces if sim and sim.enabled and view.emissive else None
        if mode==0 and (self.bound is not self.parts or self.lamp_surfaces is not surfaces):
            # Recheck the texture budget on reassignment, never on a blink.
            self.bind_materials(view)
            self.lamp_surfaces = surfaces
        mats = view.doc.get("materials",[]) if view.doc else []
        xray = getattr(view,"xray",False)
        def material(i):
            return mats[i] if 0<=i<len(mats) else {}
        edits = getattr(view,"edit_config",{}).get("material_edits",{})
        opaque,transparent = [],[]
        for draw in self.draws:
            mesh,i = draw[:2]
            if mesh in getattr(view,"hidden",()):
                continue
            alpha = material(i).get("alphaMode","OPAQUE")
            glass = i>=0 and i<len(view.rows) and glass_preview(view.rows[i],material(i),edits.get(str(i),{}))
            blend = mode==0 and (alpha=="BLEND" or (glass and alpha!="MASK"))
            (transparent if blend or xray else opaque).append(draw)
        if transparent:
            yaw,pitch = np.radians([view.yaw,view.pitch])
            axis = [-np.sin(yaw)*np.cos(pitch),np.sin(pitch),np.cos(yaw)*np.cos(pitch)]
            if getattr(view,"cabin_camera",None):axis=view.cabin_camera.axis
            transparent.sort(key=lambda d: d[5]@axis)
        opaque.sort(key=lambda d: d[1])
        self.environment.render(view,self,opaque)
        cabin=getattr(view,"cabin_camera",None)
        section=cabin and cabin.mode=="cut"
        if section:g.glDepthRange(cabin.zmin,1.)
        g.glUniform1i(self.loc("mode"),mode)
        driven = {self.draws[i][2] for i in sim.controlled if i<len(self.draws)} if sim and sim.enabled else set()
        panel = getattr(view,"lighting",None)
        if (mode==0 and panel and panel.preview.isChecked() and not (sim and sim.enabled)
                and not getattr(view,"drawing_lights",False)):
            # Discarded mask pixels must not show the old emitter underneath.
            # Never blank a different island on a partially selected primitive.
            driven.update(self.draws[p.index][2] for p in panel.overlay
                          if p.mask and p.indices.size==self.draws[p.index][3])
        g.glBindBuffer(g.GL_ARRAY_BUFFER,self.buffers[0])
        g.glBindBuffer(g.GL_ELEMENT_ARRAY_BUFFER,self.buffers[1])
        stride = STRIDE*4
        ptr = ctypes.c_void_p
        for channel in (g.GL_VERTEX_ARRAY,g.GL_NORMAL_ARRAY,g.GL_COLOR_ARRAY):
            g.glEnableClientState(channel)
        g.glVertexPointer(3,g.GL_FLOAT,stride,ptr(0))
        g.glNormalPointer(g.GL_FLOAT,stride,ptr(12))
        g.glColorPointer(4,g.GL_FLOAT,stride,ptr(24))
        for i in range(7):
            g.glClientActiveTexture(g.GL_TEXTURE0+i)
            g.glEnableClientState(g.GL_TEXTURE_COORD_ARRAY)
            g.glTexCoordPointer(4 if i>=4 else 2,g.GL_FLOAT,stride,ptr(40+i*8 if i<5 else 88+(i-5)*16))

        if mode==2:
            if not xray:
                # Reject hidden edges, even for double-sided and interleaved meshes.
                g.glColorMask(False,False,False,False)
                g.glDepthMask(True)
                g.glEnable(g.GL_POLYGON_OFFSET_FILL)
                g.glPolygonOffset(1.,1.)
                for _,slot,offset,count,_,_ in opaque:
                    (g.glDisable if material(slot).get("doubleSided",False) else g.glEnable)(g.GL_CULL_FACE)
                    g.glDrawElements(g.GL_TRIANGLES,count,g.GL_UNSIGNED_INT,ptr(offset))
                g.glDisable(g.GL_POLYGON_OFFSET_FILL)
                g.glColorMask(True,True,True,True)
                g.glDepthFunc(g.GL_LEQUAL)
            g.glPolygonMode(g.GL_FRONT_AND_BACK,g.GL_LINE)
        previous = None
        visible = opaque + transparent
        legacy = view.selection_style == "solid"
        highlights = set()
        if view.selection:
            hidden = getattr(view, "hidden", ())
            highlights = {draw[2] for index, draw in enumerate(self.draws)
                          if draw[0] not in hidden and view.part_selected(index)}
        # Consecutive materials often differ only in pigment and texture.
        # Keep state local to one uninterrupted pass, never across GL contexts,
        # frames, shader changes or selection overlays.
        sent={}
        def uniform(write,name,*values):
            if sent.get(name)!=values:
                write(self.loc(name),*values)
                sent[name]=values
        raster=None
        slots=[None]*len(SLOTS)
        for mesh,i,offset,count,refs,_ in visible:
            selected = legacy and offset in highlights
            key = i,tuple(bool(x) for x in refs)
            controlled = offset in driven
            if (key,selected,controlled)!=previous:
                mat = material(i)
                row = view.rows[i] if 0<=i<len(view.rows) else {}
                edit = edits.get(str(i),{})
                alpha = mat.get("alphaMode","OPAQUE")
                blend = mode==0 and (alpha=="BLEND" or (glass_preview(row,mat,edit) and alpha!="MASK"))
                opacity = -1. if blend else 1.
                state=not mat.get("doubleSided",False),not (blend or xray)
                if state!=raster:
                    (g.glEnable if state[0] else g.glDisable)(g.GL_CULL_FACE)
                    g.glDepthMask(state[1])
                    raster=state
                uniform(g.glUniform1f,"opacity",.14 if xray else opacity)
                uniform(g.glUniform1i,"dielectricPane",bool(blend and row.get("role")=="glass"))
                uniform(g.glUniform1i,"selected",selected)
                uniform(g.glUniform1f,"cutoff",mat.get("alphaCutoff",.5) if alpha=="MASK" else -1.)
                uniform(g.glUniform1i,"unlit","KHR_materials_unlit" in mat.get("extensions",{}))
                uniform(g.glUniform4f,"tint",*row.get("linear",(.55,.55,.55,1.)))
                metal,rough,coat = appearance(row, edit)
                source = active_surface(mat, row)
                uniform(g.glUniform1i,"specularMap",bool(source.get("map")))
                uniform(g.glUniform3f,"intensityMask",*source.get("mask",(1.,0.,0.)))
                ext = mat.get("extensions",{})
                spec = ext.get("KHR_materials_specular",{})
                uniform(g.glUniform3f,"specColour",*spec.get("specularColorFactor",(1.,1.,1.)))
                env, fresnel, ink, width = paint_response(row, mat)
                uniform(g.glUniform3f,"paintResponse",env,fresnel,ink)
                uniform(g.glUniform1f,"coatRough",width)
                uniform(g.glUniform1f,"aoStrength",mat.get("occlusionTexture",{}).get("strength",1.))
                intensity = 1. if "_gtaSurface" in mat and not source else row.get("specular",1.)
                uniform(g.glUniform4f,"surface",metal,rough,source.get("intensity",intensity),coat)
                uniform(g.glUniform1f,"normalScale",source.get("bumpiness",mat.get("normalTexture",{}).get("scale",1.)))
                glow = row.get("emission",(0.,0.,0.))
                if not view.emissive or controlled:
                    glow = (0.,0.,0.)
                uniform(g.glUniform3f,"emission",*glow)
                handles = self.handles[key] if mode==0 else (0,)*len(SLOTS)
                uniform(g.glUniform4f,"maps",*map(bool,handles[:4]))
                uniform(g.glUniform4f,"moreMaps",*map(bool,handles[4:]))
                for slot,handle in enumerate(handles):
                    # An unassigned channel is excluded by maps/moreMaps. Do not bind
                    # zero for every missing texture on every single material.
                    if handle and slots[slot]!=handle:
                        g.glActiveTexture(g.GL_TEXTURE0+slot)
                        g.glBindTexture(g.GL_TEXTURE_2D,handle)
                        slots[slot]=handle
                previous = key,selected,controlled
            g.glDrawElements(g.GL_TRIANGLES,count,g.GL_UNSIGNED_INT,ptr(offset))
        g.glDisable(g.GL_CULL_FACE)
        if (panel or driven) and not getattr(view, "drawing_lights", False):
            self.lighting_pass(view, mode, panel, highlights, legacy)
        else:
            self.overlay.set_islands(None, (), ())
        if not legacy and (highlights or self.overlay.ranges):
            self.overlay.render(self, view, visible, highlights, mode)
        if section:g.glDepthRange(0.,1.)
        for i in range(7,11):
            g.glActiveTexture(g.GL_TEXTURE0+i)
            g.glBindTexture(g.GL_TEXTURE_2D,0)
        for i in reversed(range(7)):
            g.glClientActiveTexture(g.GL_TEXTURE0+i)
            g.glDisableClientState(g.GL_TEXTURE_COORD_ARRAY)
            g.glActiveTexture(g.GL_TEXTURE0+i)
            g.glBindTexture(g.GL_TEXTURE_2D,0)
        g.glBindBuffer(g.GL_ARRAY_BUFFER,0)
        g.glBindBuffer(g.GL_ELEMENT_ARRAY_BUFFER,0)
        g.glDisableClientState(g.GL_COLOR_ARRAY)
        g.glPolygonMode(g.GL_FRONT_AND_BACK,g.GL_FILL)
        g.glDepthFunc(g.GL_LESS)
        g.glDepthMask(True)
        g.glDisableClientState(g.GL_VERTEX_ARRAY)
        g.glDisableClientState(g.GL_NORMAL_ARRAY)
        g.glUseProgram(0)
