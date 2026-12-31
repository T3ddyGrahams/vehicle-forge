"""Build separate native shader records and owned textures for glTF materials."""
import hashlib
import struct
import zlib
from reference_fragment import append, VIRTUAL, PHYSICAL


def solid_png(rgba):
    def chunk(tag,data):
        return struct.pack(">I",len(data))+tag+data+struct.pack(">I",zlib.crc32(tag+data))
    scan = (b"\0"+bytes(rgba)*4)*4
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",4,4,8,6,0,0,0))
            +chunk(b"IDAT",zlib.compress(scan))+chunk(b"IEND",b""))


def srgb(value):
    return round(255*(12.92*value if value<=.0031308 else 1.055*value**(1/2.4)-.055))


def parameter_hash(name):
    value=0
    for byte in name.lower().encode("ascii"):
        value=((value+byte)*1025)&0xffffffff
        value^=value>>6
    value=(value*9)&0xffffffff
    return ((value^(value>>11))*32769)&0xffffffff


def write_surface_constants(fragment, block, reflected, values):
    """Write only named parameters of the cloned shader."""
    buffers=sorted({c["buffer"] for c in reflected})
    for name,value in values.items():
        matches=[c for c in reflected if int(c["hash"],16)==parameter_hash(name)]
        if len(matches)!=1 or matches[0]["count"]!=len(value):
            raise ValueError(f"Incompatible native shader parameter {name}")
        c=matches[0]
        dest=fragment.ptr(block+8*buffers.index(c["buffer"]))+c["offset"]
        struct.pack_into(f"<{len(value)}f",fragment.v,dest,*value)


def write_emission_constants(fragment, block, reflected, strength):
    """The owned sRGB sampler already includes the source colour exactly once."""
    # The clone can carry a donor tint. Exposure, bloom and other surroundings
    # are properties of a particular frame, not material colour transforms.
    values = {"emissiveColorMultiplier": (1., 1., 1.), "emissiveMultiplier": (strength,)}
    if any(int(c["hash"],16) == parameter_hash("emissiveGammaExponent") for c in reflected):
        values["emissiveGammaExponent"] = (1., 1., 1.)
    write_surface_constants(fragment, block, reflected, values)


def choose_shader(material):
    from automotive import classify
    return classify(material)["shader"]


def white_led_slots(doc, rows, lamps, overrides, front_emitters=None):
    """Identify neutral front emitters for island splitting and distant diffuse maps."""
    import re
    from vehicle_lighting import EXCLUDE, HINTS, label_text
    if front_emitters is not None:
        return {i for i, front in front_emitters.items() if front and rows[i]["role"] == "light"
                and not rows[i].get("authoredEmission") and rows[i]["name"] not in overrides and min(rows[i]["emission"]) > 0
                and len(set(rows[i]["emission"])) == 1}
    accepted, other = set(), set()
    for lamp in lamps.values():
        idx = lamp["material"]
        label = label_text(lamp["label"])
        front = re.search(r"head ?(?:light|lamp)|\bdrls?\b|day ?(?:time|light|running)|(?:low|high) ?beam", label)
        conflict = EXCLUDE.search(label) or re.search(
            r"\b(red|amber|orange|blue|purple|violet|pink|green|rgb|yellow|rear|tail)\b", label) or any(
            re.search(pattern, label) for role, pattern in HINTS
            if role not in ("low", "high", "daytime"))
        (accepted if front and not conflict else other).add(idx)
    # A shared material may also be used by a primitive excluded by detection.
    seen = {tuple(map(int, key.split(":")[:2])) for key in lamps}
    for i, node in enumerate(doc["nodes"]):
        if "mesh" in node:
            for j, prim in enumerate(doc["meshes"][node["mesh"]]["primitives"]):
                if (i,j) not in seen:
                    other.add(prim.get("material"))
    return {i for i in accepted - other if i >= 0 and rows[i]["role"] == "light"
            and not rows[i].get("authoredEmission") and rows[i]["name"] not in overrides and min(rows[i]["emission"]) > 0
            and len(set(rows[i]["emission"])) == 1}


def neutral_map(data):
    from PIL import Image, ImageChops
    from io import BytesIO
    with Image.open(BytesIO(data)) as image:
        r,g,b = image.convert("RGB").split()
        return all(ImageChops.difference(ch,g).getextrema()[1] <= 2 for ch in (r,b))


def led_mask(data):
    """Use bright neutral texels as coverage, never a solid emissive housing."""
    from io import BytesIO
    from PIL import Image, ImageChops
    with Image.open(BytesIO(data)) as im:
        r,g,b,a = im.convert("RGBA").split()
    lo = ImageChops.darker(ImageChops.darker(r,g),b)
    hi = ImageChops.lighter(ImageChops.lighter(r,g),b)
    neutral = ImageChops.subtract(hi,lo).point(lambda x: max(0,255-12*x))
    coverage = lo.point(lambda x: min(255,max(0,(x-135)*4)))
    mask = ImageChops.multiply(ImageChops.multiply(coverage,neutral),a)
    output=BytesIO()
    Image.merge("RGB",(mask,mask,mask)).save(output,"PNG")
    return output.getvalue()


def front_variants(appearance, regions, overrides, white_leds):
    """Local material slots for front islands sharing rear or housing materials."""
    rows, materials = appearance["automotive"], appearance["materials"]
    selected, slots = {}, {}
    has_emitters = bool(white_leds) or any(
        rows[i]["role"] == "light" and min(rows[i]["emission"]) > 0
        and len(set(rows[i]["emission"])) == 1
        for i,_,_,*flags in regions.values() if len(flags)<2 or flags[1]!="reverse")
    sides = {}
    for i,side,*_ in regions.values():
        sides.setdefault(i,set()).add(side)
    for key,(idx,side,vertices,*flags) in regions.items():
        normalize = bool(flags and flags[0])
        role = flags[1] if len(flags)>1 else ""
        row, mat = rows[idx], materials[idx]
        if row.get("authoredEmission") or (idx in white_leds and role != "daytime") or row["name"] in overrides:
            continue
        rgb = row["emission"]
        atlas = (not has_emitters and row["role"] in ("chrome","metal","gloss","matte") and not any(rgb)
                 and "emissiveTexture" not in mat and "baseColorTexture" in mat.get("pbrMetallicRoughness",{})
                 and sides[idx] >= {"left","right"})
        if not atlas and not (row["role"]=="light" and min(rgb)>0 and len(set(rgb))==1):
            continue
        variant = (idx, normalize, role)
        if variant not in slots:
            slot = slots[variant] = len(rows)
            white_leds.add(slot)
            if atlas:
                # The UV mask selected the islands already. Sampling it a second
                # time as emission darkens the subpixel strips at native mips.
                # Preserve the diffuse atlas, emit only on the selected faces.
                ext=dict(mat.get("extensions",{}))
                ext["KHR_materials_emissive_strength"]={"emissiveStrength":10.}
                materials.append(dict(mat,emissiveFactor=[1.,1.,1.],extensions=ext))
            elif role == "daytime":
                # Reuse the existing automatic LED emission level for dedicated
                # neutral DRLs; explicit surface edits can still replace it.
                ext=dict(mat.get("extensions",{}))
                strength=ext.get("KHR_materials_emissive_strength",{}).get("emissiveStrength",1.)
                ext["KHR_materials_emissive_strength"]={"emissiveStrength":max(strength,10.)}
                materials.append(dict(mat,extensions=ext))
            else:
                materials.append(mat)
            rows.append(dict(row,role="light",shader="5a693bbe",ledIslands=atlas,neutralEmission=normalize,neutralRole=role,notes=list(row["notes"])))
        node,prim,_=map(int,key.split(":"))
        selected.setdefault((node,prim),{}).update(dict.fromkeys(vertices,slots[variant]))
    return selected


def select_template(shaders, family, fragment=None):
    """Match the native family and minimize auxiliary sampler inheritance."""
    matches = [s for s in shaders if s["name_hash"] == family]
    if family == "fa9cc069" and len(matches)>1 and fragment is not None:
        from vehicle_glass import primary_template
        return primary_template(fragment,shaders) or matches[0]
    if family == "412da645" and matches:
        # The first standard material can be dashboard trim. Even within
        # one family, auxiliary maps and associated constants can differ.
        required = {"c8e8c282", "c6f46e79", "1e77bf4c"}
        compatible = [s for s in matches if required <= {t["param_hash"] for t in s["textures"]}]
        if not compatible:
            raise ValueError("Missing native diffuse, specular or bump sampler in opaque family")
        def score(s):
            # A corrected name lookup can reveal previously omitted slots.
            # Prefer the stock neutral bump used on other families
            # over model-specific trim, even if descriptor counts tie.
            if fragment is None:
                return (len(s["textures"]),)
            from native_finishes import sampler_objects
            from reference_data import texture_name_hash
            bump = sampler_objects(fragment,s)["1e77bf4c"]
            shared = texture_name_hash(fragment,bump) in common_normals
            return (not shared,len(s["textures"]))
        if fragment is not None:
            from native_finishes import sampler_objects
            from reference_data import texture_name_hash
            common_normals = {texture_name_hash(fragment,slots["1e77bf4c"])
                              for candidate in shaders if candidate["name_hash"] in ("fa9cc069","5a693bbe")
                              for slots in [sampler_objects(fragment,candidate)] if "1e77bf4c" in slots}
        return min(compatible, key=score)
    if matches:
        return matches[0]
    for shader in shaders:
        if shader["name_hash"] == "476ac73a":
            return shader
    raise ValueError("No compatible native material for "+family)


def clone_descriptor(f, source, donor, *, samplers=None):
    """Relocate a reflected material. No reference may escape its fragment."""
    def copy(at,size):
        if not 0<=at<=len(source.v)-size:
            raise ValueError("Native material lies outside its fragment")
        return append(f.v,source.v[at:at+size])

    record=donor["record_off"]
    shader=copy(record,64)
    info=source.ptr(record+32)
    slot_count=source.v[info+1]
    # The native block owns the constant-buffer table, constant bytes and
    # texture slots contiguously (OpenRage material::lay). Keep relative
    # placement as well as the shader's measured serialized-length field.
    old_block=source.ptr(record+8)
    old_slots=source.ptr(record+16)
    if old_slots < old_block:
        raise ValueError("unexpected shader block ordering")
    block=copy(old_block,old_slots-old_block+8*slot_count)
    f.link(shader+8,block)
    slots=block+old_slots-old_block
    f.link(shader+16,slots)
    buffers=source.v[info]
    for i in range(buffers):
        orig=source.ptr(old_block+8*i)
        if not old_block <= orig < old_slots:
            raise ValueError("constant buffer outside material block")
        f.link(block+8*i,block+orig-old_block)
    f.link(shader+32,copy(info,8+8*source.v[info+4]))
    if source is not f:
        # Slots 7 and 8 of the glass family are null. The word at +24
        # is the native blend flag. Only the three known pointer fields
        # above can be relocated on these verified layouts.
        glass=donor["name_hash"]=="fa9cc069"
        if (donor["name_hash"] not in ("412da645","29648098","fa9cc069")
                or (buffers,slot_count)!=(1,18 if glass else 7)
                or struct.unpack_from("<Q",source.v,record+24)[0]!=(2 if glass else 0)
                or any(source.v[record+40:record+56])
                or (glass and (source.v[info+4]!=90 or old_slots-old_block!=408
                               or any(source.v[old_slots+56:old_slots+72])))):
            raise ValueError("Unexpected shared shader descriptor")
        assigned={r["param"]:r["param_hash"] for r in donor["textures"]}
        for i in range(slot_count):
            if struct.unpack_from("<Q",source.v,old_slots+8*i)[0]:
                if i not in assigned or not samplers or assigned[i] not in samplers:
                    raise ValueError("Unresolved shared sampler")
                obj=samplers[assigned[i]]
                if not 0<=obj<len(f.v):
                    raise ValueError("Invalid local texture slot")
                f.link(slots+8*i,obj)
    return shader,slot_count,block,slots


def local_opaque(f, shaders):
    return _local_template(f, shaders, "412da645", "_hi")


def _render_pass(fragment, record):
    return fragment.v[record+57], fragment.v[record+60]


def group_cutouts(sections, fragment, base, materials):
    """Match stock drawables that use both a solid and a cutout surface."""
    if not any(m.get("alphaMode") == "MASK" for m in materials):
        return
    table = fragment.ptr(fragment.group + 16)
    buckets = {}
    for slot, material in enumerate(materials, base):
        shader = fragment.ptr(table + 8*slot)
        family, = struct.unpack_from("<I", fragment.v, shader)
        state = _render_pass(fragment, shader)
        mode = material.get("alphaMode", "OPAQUE")
        if family == 0x412da645 and state == (3, 8) and mode == "MASK":
            buckets[slot] = 3
        elif (family in (0x412da645, 0x476ac73a) and state == (0, 1)
              and mode == "OPAQUE" and not material.get("emissiveFactor")):
            buckets[slot] = 0
    # Keep glass (including shatter indices), generated lights and retained
    # donor sections in place. Move entire records before the geometry,
    # material, joint and bounds tables are derived from the section list.
    positions = [i for i, row in enumerate(sections) if row[1] in buckets]
    ordered = sorted((sections[i] for i in positions), key=lambda row: buckets[row[1]])
    for index, row in zip(positions, ordered):
        sections[index] = row


def _decal_template(f, shaders, standard):
    """Keep the native draw bucket and mask together with their complete descriptor."""
    def decal(s):
        if s["name_hash"] != "412da645":
            return False
        return _render_pass(f, s["record_off"]) == (3, 8)

    if decal(standard):
        return standard
    candidates = [s for s in shaders if decal(s)]
    if candidates:
        return select_template(candidates, "412da645", f)
    # Some medium and distant tiers have only an opaque surface. Relocate
    # the pinned declaration using the same fragment-local sampler checks.
    shared, _ = _local_template(f, shaders, "412da645", "_hi", optional=True)
    return shared if shared and decal(shared) else None


def local_glass(f, shaders, tier):
    """Build a static vehicle glass descriptor using the matching stock tier.

    This does not create a window controller, collision mesh or shatter map.
    The same path is used by compatibility measurement on a scratch fragment.
    """
    return _local_template(f, shaders, "fa9cc069", tier)


def _external_name(f, obj):
    """Read only the native external texture identity, never an embedded image."""
    from reference_data import texture_name_hash
    name=texture_name_hash(f,obj)
    handle=struct.unpack_from("<Q",f.v,f.ptr(obj+48)+8)[0]
    return name,handle


def _glass_reference(f,source,obj):
    """Relocate a typed external reference. All three links stay in this resource."""
    # These are 80-byte external texture handles, not texture dictionaries.
    # An unexpected layout might contain more pointers or resident image data.
    expected=struct.pack("<6Q",0,0,0x980,0,0,0)
    tail=struct.pack("<IHH8sQ",0,1,1,bytes.fromhex("ff00010000000100"),0)
    if (source.v[obj:obj+48]!=expected or source.v[obj+56:obj+80]!=tail):
        raise ValueError("Unrecognized external glass texture layout")
    name,handle=_external_name(source,obj)
    if not name or not handle:
        raise ValueError("Missing external glass texture identity")
    prefix=append(f.v,struct.pack("<QQ",6,name))
    link=append(f.v,struct.pack("<QQ",0,handle))
    f.link(link,prefix+5)
    result=append(f.v,expected+bytes(8)+tail)
    f.link(result+48,link)
    if _external_name(f,result)!=(name,handle):
        raise ValueError("External glass texture identity changed")
    return result


def _local_template(f, shaders, family, tier, *, optional=False):
    """Resolve the same-build descriptor entirely within the destination tier."""
    glass=family=="fa9cc069"
    if (not glass and family not in ("412da645", "29648098")) or (
            tier not in ("_hi", "_mid") and not (glass and tier=="")):
        raise ValueError("No compatible shared shader declaration")
    from donor_profiles import pinned_reference
    from native_finishes import AUX, neutral_auxiliary, sampler_objects
    from reference_data import reference
    from reference_fragment import ReferenceFragment

    path,_=reference()
    template,row=reference(path.stem+tier+".zft")
    pinned_reference(path.stem,tier,row)
    source=ReferenceFragment(template)
    originals=row["drawable"]["shaders"]
    ref=select_template(originals,family,source)
    inputs=sampler_objects(source,ref)
    opaque=family=="412da645"
    neutral=neutral_auxiliary(source,originals) if opaque else {}
    required={"c8e8c282","739e3d0d","c6f46e79","1e77bf4c"} | (AUX if opaque else {"8e0d63ee"})
    if glass:
        required=(required-{"8e0d63ee"})|AUX|{
            "eb05325e","49b14848","1ec9b02b","1ab4ab97","2f4646cf",
            "150ee289","f151c063","84d22f74","7bace7bd","815bad47"}
    if ref["name_hash"]!=family or (opaque and not neutral) or set(inputs)!=required:
        raise ValueError("No verified shared material template for "+family)

    available={}
    for shader in shaders:
        if shader["textures"]:
            for obj in sampler_objects(f,shader).values():
                available.setdefault(_external_name(f,obj),obj)
    resolved={}
    for key,obj in inputs.items():
        # No donor diffuse artwork. The colour input is always overwritten
        # by an owned source texture. Both overlay slots start neutral.
        if opaque and (key in AUX or key=="c8e8c282"):
            obj=neutral.get(key,next(iter(neutral.values())))
        token=_external_name(source,obj)
        if token not in available:
            # Glass-less donors omit these external references. The colour
            # and specular slots will be replaced by owned source textures.
            # Keep the common normal, auxiliary and environment checks intact.
            if not glass or key not in {"c8e8c282","c6f46e79","49b14848","1ab4ab97","2f4646cf","f151c063"}:
                if optional:
                    return None, {}
                raise ValueError("Missing shared texture identity for sampler "+key)
            available[token]=_glass_reference(f,source,obj)
        resolved[key]=available[token]
    record,_,_,_=clone_descriptor(f,source,ref,samplers=resolved)
    return dict(ref, record_off=record, sharedTemplate=row["source_sha256"]), {k:resolved[k] for k in AUX if k in resolved}


class MaterialCompiler:
    def __init__(self,fragment,drawable,work,tool):
        self.f,self.shaders,self.work,self.tool=fragment,drawable["shaders"],work,tool
        self.textures={}
        self.templates=[]
        self.surface_slots=set()
        self.signal_inputs={}
        self.vehicle_channels={}
        from native_finishes import neutral_auxiliary
        self.auxiliary=neutral_auxiliary(fragment,self.shaders)
        self.work.mkdir(exist_ok=True,parents=True)

    def texture(self, data, linear, two_channels=False):
        # data is an encoded source image or a constant fallback.
        import mmh3
        name="gltf_"+hashlib.sha256(bytes([linear,two_channels])+data).hexdigest()[:20]
        if name in self.textures:
            return self.textures[name][1]
        directory=self.work/name
        if not directory.exists():
            image=self.work/(name+".image")
            # The native encoder selects the decoder by file extension.
            image=image.with_suffix(".png" if data.startswith(b"\x89PNG") else ".jpg")
            image.write_bytes(data)
            import build_events
            if build_events.on_stage: print("Texture conversion  /  "+str(name),flush=True)
            build_events.run_tool([self.tool,image,name,directory]+(["--linear-rg"] if two_channels else ["--linear"] if linear else []),check=True)
        v=(directory/"virtual.bin").read_bytes()
        p=(directory/"physical.bin").read_bytes()
        def ptr(at):return struct.unpack_from("<Q",v,at)[0]-VIRTUAL
        source=ptr(ptr(48))
        hash32=struct.unpack_from("<I",v,ptr(32))[0]
        if struct.unpack_from("<HH",v,56)!=(1,1) or ptr(source+40)!=source+80:
            raise ValueError("unrecognized texture object")
        f=self.f
        obj=append(f.v,v[source:source+112])
        pixel=append(f.p,p,65536)
        struct.pack_into("<Q",f.v,obj+24,PHYSICAL+pixel)
        f.link(obj+40,obj+80)
        record=append(f.v,struct.pack("<QQQQ",6,hash32,0,mmh3.hash64(name.encode(),signed=False)[0]))
        f.link(record+16,record+5)
        f.link(obj+48,record+16)
        self.textures[name]=(hash32,obj)
        return obj

    def compile(self,appearance,root,white_leds=(),*,tier=None):
        f=self.f; old_table=f.ptr(f.group+16)
        count=struct.unpack_from("<H",f.v,f.group+24)[0]
        table=bytearray(f.v[old_table:old_table+8*count])
        from automotive import plan
        rows=appearance.get("automotive") or plan(appearance)
        shared = {}
        families = {s["name_hash"] for s in self.shaders}
        needed = {r["shader"] for r in rows} - families
        if "412da645" in needed and "476ac73a" not in families:
            shared["412da645"],aux=local_opaque(f,self.shaders)
            self.auxiliary.update(aux)
        if "fa9cc069" in needed:
            shared["fa9cc069"],_=local_glass(f,self.shaders,tier)
        if "29648098" in needed and tier in ("_hi","_mid"):
            shared["29648098"],_=_local_template(f,self.shaders,"29648098",tier)
        from native_finishes import LAYERS, COLOUR, SPECULAR, NORMAL
        pairs = COLOUR | SPECULAR | NORMAL | {"c8e8c282"}
        complete = next((s for name in ("4aa38282", "476ac73a") for s in self.shaders
                         if s["name_hash"] == name and pairs <= {t["param_hash"] for t in s["textures"]}), None)
        for index,(material,row) in enumerate(zip(appearance["materials"],rows,strict=True)):
            family=row["shader"]
            if family == "4aa38282" and row.get("surfaceProfile") == "nativeTwoLayer":
                if complete is not None:
                    shared[family] = complete
                elif not row.get("vehicleChannel") and ("412da645" in families or "412da645" in shared):
                    family = "412da645"
                    row["notes"].append("No compatible paired samplers on this tier. Using the source opaque response.")
            if family not in shared:
                shared[family]=select_template(self.shaders,family,f)
            donor=shared[family]
            if (family == "412da645" and material.get("alphaMode") == "MASK"
                    and material.get("pbrMetallicRoughness", {}).get("baseColorTexture")
                    and "explicit role override" not in row["notes"]):
                if "decal" not in shared:
                    shared["decal"] = _decal_template(f, self.shaders, donor)
                if shared["decal"] is not None:
                    donor = shared["decal"]
                else:
                    row["notes"].append("No compatible decal template on this tier. Keeping the surface fallback.")
            layered = row.get("surfaceProfile") == "nativeTwoLayer" and family in LAYERS
            if layered:
                present = {t["param_hash"] for t in donor["textures"]}
                if not (COLOUR | SPECULAR | NORMAL | {"c8e8c282"}) <= present:
                    raise ValueError("Incompatible rigid vehicle surface samplers")
                self.surface_slots.add(index)
                if row.get("vehicleChannel"):
                    self.vehicle_channels[index]=row["vehicleChannel"]
            self.templates.append(donor)
            family=donor["name_hash"]
            if family!=row["shader"]:
                warning="LOD template substitutes "+family+" for "+row["shader"]
                if warning not in row["notes"]:
                    row["notes"].append(warning)
            shader,slot_count,block,slots=clone_descriptor(f,f,donor)
            strength=material.get("extensions",{}).get("KHR_materials_emissive_strength",{}).get("emissiveStrength",1)
            if family=="5a693bbe":
                write_emission_constants(f, block, donor["constants"], strength)
            pbr=material.get("pbrMetallicRoughness",{})
            optics = row.get("surfaceResponse", {})
            from gta5_surface import native_surface, normal_xy
            surface = material.get("_gtaSurface", {}) if row["role"] not in ("light", "glass") else {}
            if optics.get("packedResponse"):
                if optics.get("basis") == "paint scalar":
                    surface = dict(surface, intensity=optics["intensity"])
                    if optics["intensity"] > 1:
                        surface["authoredIntensity"] = True
            if (optics.get("basis") == "estimated F0" and not surface.get("map")
                    and not pbr.get("metallicRoughnessTexture") and family not in ("29648098", "5a693bbe")):
                surface = dict(surface, intensity=optics["intensity"])
            rgba=pbr.get("baseColorFactor",[1,1,1,1])
            if family=="fa9cc069" and material.get("alphaMode","OPAQUE")=="OPAQUE":
                rgba=[*rgba[:3],row.get("linear",rgba)[3]]
            def image(ref,factors,linear_rg=False):
                if set(ref.get("extensions", {})) - {"KHR_texture_transform"}:
                    raise ValueError("Unsupported texture coordinate extension")
                tex=appearance["textures"][ref["index"]]
                data=(root/appearance["images"][tex["source"]]["path"]).read_bytes()
                if not linear_rg and all(x==1 for x in factors):
                    return data
                from material_pixels import bake
                return bake(data,factors,linear_rg=linear_rg)

            def colour(ref,factors):
                return image(ref,factors) if ref else solid_png(
                    [*(srgb(x) for x in factors[:3]),round(255*factors[3])])

            diffuse=(solid_png([255,255,255,255]) if index in self.vehicle_channels
                     else colour(pbr.get("baseColorTexture"),rgba))
            if family=="fa9cc069" and material.get("_glassCoverage"):
                from material_pixels import glass_coverage
                diffuse=glass_coverage(diffuse,image(material["_glassCoverage"],[1]*4),
                                       uniform=not pbr.get("baseColorTexture"))
            if family=="476ac73a" and index in white_leds and not row.get("ledIslands"):
                # The distant template only samples diffuse. Keep the lamp's
                # luminance detail and alpha, without a second shader correction.
                mask=material.get("emissiveTexture")
                if not mask or neutral_map(image(mask,[1]*4)) or (row.get("neutralEmission") and mask==pbr.get("baseColorTexture")):
                    from PIL import Image
                    from io import BytesIO
                    with Image.open(BytesIO(diffuse)) as source:
                        gray=source.convert("L")
                        output=BytesIO()
                        Image.merge("RGBA",(gray,gray,gray,source.convert("RGBA").getchannel("A"))).save(output,"PNG")
                        diffuse=output.getvalue()
            bindings={"c8e8c282":self.texture(diffuse,False)}
            if family=="29648098":
                from signal_lamps import signal_texture
                neutral=self.texture(signal_texture(material,row,image),False)
                glow = self.texture(signal_texture(material, row, image, emission=True), False) if row.get("opticalMask") else neutral
                bindings["c8e8c282"], bindings["8e0d63ee"] = neutral, glow
                self.signal_inputs[index] = (neutral, glow)
            finish = row.get("paintFinish", {})
            # Explicit native respray keeps the pre-existing live palette and
            # its colour mask. Never replace ink, glass or signal samplers.
            paint_map = None
            if (finish.get("mapped") and row["role"] not in ("light","glass")
                    and family in {"412da645","4aa38282","476ac73a"}
                    and (index not in self.vehicle_channels or material.get("_paintEdit"))):
                from paint_finish import ink_layer, packed
                ink = ink_layer(material)
                paint_map = packed(finish, image(ink,[1]*4) if ink else None)
            if family in {"412da645","5a693bbe","fa9cc069","29648098"}:
                params, scalars = native_surface(surface,row["roughness"])
                if family == "412da645" and optics.get("packedResponse") and "fresnel" in optics:
                    # An isolated authored Fresnel is not a specular intensity.
                    params["fresnel"] = (optics["fresnel"],)
                if family == "fa9cc069":
                    # Retain the native glass switch and transmission inputs.
                    params = {}
                normal = material.get("normalTexture")
                has_bump=any(t["param_hash"]=="1e77bf4c" for t in donor["textures"])
                if normal and has_bump:
                    normal_data = normal_xy(image(normal,[1]*4))
                    if normal_data:
                        bindings["1e77bf4c"]=self.texture(normal_data,True,two_channels=True)
                        params.setdefault("bumpiness",(float(normal.get("scale",1.)),))
                    else:
                        params.pop("bumpiness",None)
                        warning="Unrecognized normal encoding, preserving geometry normals"
                        if warning not in row["notes"]:
                            row["notes"].append(warning)
                if has_bump and "1e77bf4c" not in bindings:
                    # Also own the descriptor on paint and ordinary glTF.
                    # Zero-length XY perturbation in unsigned linear BC5.
                    flat=solid_png([128,128,0,255])
                    bindings["1e77bf4c"]=self.texture(flat,True,two_channels=True)
                    params["bumpiness"]=(0.,)
                if not has_bump:
                    params.pop("bumpiness",None)
                    if normal:
                        warning="No native normal sampler on this tier"
                        if warning not in row["notes"]:
                            row["notes"].append(warning)
                if paint_map is not None:
                    params["specMapIntMask"] = (1.,0.,0.)
                    # The ordinary body descriptor has a dedicated angular
                    # term. Keep the requested value across donor changes.
                    if any(int(c["hash"],16)==parameter_hash("fresnel") for c in donor["constants"]):
                        params["fresnel"] = (finish["fresnelFactor"],)
                    bindings["c6f46e79"]=self.texture(paint_map,True,two_channels=True)
                elif surface.get("map"):
                    bindings["c6f46e79"]=self.texture(image(surface["map"],[1]*4),True)
                elif scalars is not None:
                    if family == "412da645":
                        # Every scalar is encoded in R. G stores roughness.
                        # A donor channel selector must never read G/B as gain.
                        params.setdefault("specMapIntMask",(1.,0.,0.))
                    data=solid_png([*(round(255*x) for x in scalars),0,255])
                    bindings["c6f46e79"]=self.texture(data,True,two_channels=True)
                if family=="29648098":
                    # Preserve the measured native switch controls, including
                    # the identity gamma. Never use general static emission gain.
                    params={k:v for k,v in params.items() if k=="bumpiness"}
                write_surface_constants(f,block,donor["constants"],params)
            # Distant opaque templates can expose paired inputs even on a
            # baked colour. Own those samplers without switching the vehicle
            # into the respray vertex layout or reading the donor palette.
            # A distant opaque template still reads both specular and normal
            # pairs. Keep the donor's vertex layout, own all sampled maps.
            paired_opaque = (family == "476ac73a" and row["shader"] == "412da645"
                             and row["role"] not in ("light","glass")
                             and pairs <= {t["param_hash"] for t in donor["textures"]})
            if layered or paired_opaque:
                normal=material.get("normalTexture")
                normal_data=normal_xy(image(normal,[1]*4)) if normal else None
                if normal and not normal_data:
                    if layered and not finish.get("mapped"):
                        raise ValueError("Invalid vehicle finish normal encoding")
                    row["notes"].append("Unrecognized normal encoding, preserving geometry normals")
                if normal_data and finish.get("mapped"):
                    from paint_finish import scaled_normal
                    normal_data=scaled_normal(normal_data,surface.get("bumpiness",normal.get("scale",1.)))
                normal_tex=self.texture(normal_data or solid_png([128,128,0,255]),True,two_channels=True)
                if index in self.vehicle_channels:
                    pair=[row["metallic"],row["roughness"]]
                    mr=pbr.get("metallicRoughnessTexture")
                    packed=image(mr,pair,True) if mr else solid_png([*(round(255*x) for x in pair),0,255])
                    from body_colour import paint_mask
                    spec_tex=self.texture(paint_mask(paint_map if paint_map is not None else packed),True)
                elif paint_map is not None:
                    spec_tex=self.texture(paint_map,True,two_channels=True)
                elif surface.get("map"):
                    spec_tex=self.texture(image(surface["map"],[1]*4),True)
                else:
                    _, pair=native_surface(surface,row["roughness"])
                    mr=pbr.get("metallicRoughnessTexture")
                    if pair is None:
                        pair=[row["metallic"],row["roughness"]]
                    packed=image(mr,pair,True) if mr else solid_png([*(round(255*x) for x in pair),0,255])
                    spec_tex=self.texture(packed,True,two_channels=True)
                bindings.update(dict.fromkeys(COLOUR,bindings["c8e8c282"]))
                bindings.update(dict.fromkeys(SPECULAR,spec_tex))
                bindings.update(dict.fromkeys(NORMAL,normal_tex))
            if family not in LAYERS and "c6f46e79" not in bindings:
                mr=[row["metallic"],row["roughness"]]
                ref=pbr.get("metallicRoughnessTexture")
                data=image(ref,mr,True) if ref else solid_png([*(round(255*x) for x in mr),0,255])
                bindings["c6f46e79"]=self.texture(data,True,two_channels=True)
            if family=="5a693bbe":
                if row.get("ledAtlas") or "_lightMask" in material:
                    from light_assignments import custom_image
                    from material_pixels import bake
                    # Select neutral chips on the authored atlas before diffuse tint,
                    # just as Studio does. Apply the emission colour separately below.
                    mask=(custom_image(material["_lightMask"]) if "_lightMask" in material
                          else led_mask(image(pbr["baseColorTexture"],[1]*4)))
                    data=bake(mask,[*material["emissiveFactor"],1])
                else:
                    factors=material["emissiveFactor"]
                    if (row.get("instrumentImage")
                            and not row.get("neutralEmission") and index not in white_leds):
                        from instrument_emission import DISPLAY_BALANCE
                        factors=[a*b for a,b in zip(factors,DISPLAY_BALANCE,strict=True)]
                        row["instrumentEmissionBalance"]=list(DISPLAY_BALANCE)
                    data=colour(material.get("emissiveTexture"),[*factors,1])
                if row.get("neutralEmission"):
                    from material_pixels import grayscale_emission
                    from PIL import Image
                    from io import BytesIO
                    output = BytesIO()
                    with Image.open(BytesIO(data)) as source:
                        grayscale_emission(source).save(output,"PNG")
                    data = output.getvalue()
                bindings["8e0d63ee"]=self.texture(data,False)
            if family=="476ac73a" and not (layered or paired_opaque):
                bindings={t["param_hash"]:bindings["c8e8c282"] for t in donor["textures"]
                          if t["param_hash"] in ("c8e8c282","346394ea","7d4f12e2")}
            # A decal/detail reference can be active even on a flat
            # material. Match the no-overlay pair on stock glass/LEDs.
            for t in donor["textures"]:
                key=t["param_hash"]
                if key in self.auxiliary:
                    bindings[key]=self.auxiliary[key]
            for key,texture in bindings.items():
                slot,=[t["param"] for t in donor["textures"] if t["param_hash"]==key]
                if not 0<=slot<slot_count:raise ValueError("texture binding outside reflected table")
                f.link(slots+8*slot,texture)
            table.extend(struct.pack("<Q",VIRTUAL+shader))
        f.link(f.group+16,append(f.v,table))
        struct.pack_into("<HH",f.v,f.group+24,len(table)//8,len(table)//8)
        dictionary=f.ptr(f.group+8) if struct.unpack_from("<Q",f.v,f.group+8)[0] else append(f.v,bytes(64))
        if struct.unpack_from("<H",f.v,dictionary+56)[0]:raise ValueError("reference already owns textures")
        ordered=sorted(self.textures.values())
        if len(set(h for h,_ in ordered))!=len(ordered):raise ValueError("texture dictionary hash collision")
        struct.pack_into("<I",f.v,dictionary+24,1)
        for off,fmt,values in ((32,"I",[h for h,_ in ordered]),(48,"Q",[VIRTUAL+x for _,x in ordered])):
            f.link(dictionary+off,append(f.v,struct.pack("<"+fmt*len(values),*values)))
            struct.pack_into("<HH",f.v,dictionary+off+8,len(values),len(values))
        f.link(f.group+8,dictionary)
        return count
