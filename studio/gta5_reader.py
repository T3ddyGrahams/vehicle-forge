"""Adapt open PC fragment records to the existing bind-pose converter."""
from xml.etree import ElementTree as ET

from gta5_records import Dictionaries, Resource, streams
from native_materials import parameter_hash


# These identifiers describe shader *interfaces*. Preserve unknown IDs for
# diagnostics instead of inferring a shader from a mod or texture filename.
SHADERS = ("vehicle_detail vehicle_detail2 vehicle_interior2 vehicle_dash_emissive_opaque "
           "vehicle_mesh vehicle_mesh_enveff vehicle_mesh2 vehicle_interior vehicle_int_mesh "
           "vehicle_int_mesh2 vehicle_tire vehicle_tyre vehicle_badges vehicle_vehglass "
           "vehicle_vehglass_inner vehicle_lightsemissive vehicle_lightsemissive_siren "
           "vehicle_dash_emissive vehicle_licenseplate vehicle_decal vehicle_decal2 "
           "vehicle_emissive vehicle_glass vehicle_shuts vehicle_paint1_enveff "
           "vehicle_paint2_enveff vehicle_paint3_enveff vehicle_paint4_enveff "
           "vehicle_paint5_enveff vehicle_paint6_enveff vehicle_paint7_enveff "
           "vehicle_paint8_enveff vehicle_paint9_enveff normal_spec default").split()
SHADERS += [f"vehicle_paint{i}" for i in range(1,10)]
PARAMETERS = ("PlateBgSampler PlateBgBumpSampler FontSampler FontNormalSampler DamageSampler "
              "envEffTexTileUV envEffThickness DamageTextureOffset DamageMultiplier BoundRadius "
              "specular2Color_DirLerp tyreDeformParams2 tyreDeformParams DistEpsilonScaleMin "
              "DistMapCenterVal FontNormalScale LicensePlateFontTint LicensePlateFontExtents "
              "NumLetters LetterSize LetterIndex2 LetterIndex1 bDebugDisplayDamageMap "
              "bDebugDisplayDamageScale matDiffuseColorTint DiffuseSampler BumpSampler SpecSampler DetailSampler DirtSampler "
              "DiffuseTex BumpTex DetailTex SpecularTex DirtTex EnvironmentSampler "
              "DiffuseSampler2 DiffuseTex2 BumpSampler2 BumpTex2 SpecSampler2 SpecularTex2 "
              "matDiffuseColor specularFalloffMult specularIntensityMult specularFresnel "
              "reflectivePower bumpiness specMapIntMask emissiveMultiplier detailSettings "
              "dirtLevel dirtLevelMod dirtColor envEffScale globalAnimUV0 globalAnimUV1").split()
NAMES = {parameter_hash(name):name for name in SHADERS+PARAMETERS}
# Equivalent constant semantics observed in paired PC editions.
ENHANCED = {0xc194ef36:"matDiffuseColor", 0x4dc15bf2:"reflectivePower",
            0x92db11fb:"specMapIntMask", 0xa98e2243:"specularIntensityMult",
            0xa1f60489:"specularFalloffMult", 0xb5fe3acb:"specularFresnel",
            0x28e1926b:"specular2Color_DirLerp", 0x7b8c45df:"envEffThickness",
            0xc788fa2a:"envEffScale", 0xe297f9da:"matDiffuseColorTint",
            0x1f385efc:"PlateBgSampler", 0x6c3fb130:"PlateBgBumpSampler",
            0xca588abf:"FontSampler", 0xca3af504:"FontNormalSampler",
            parameter_hash("DirtTex"):"DirtSampler"}


def val(parent, key, value):
    ET.SubElement(parent, key, value=str(value))


def components(values, labels="xyzw"):
    return {key:str(value) for key,value in zip(labels, values)}


def legacy_parameters(r, sh):
    n = r.uint(sh+16, "B")
    if not n:
        return
    table = r.ptr(sh)
    sizes = [r.uint(table+16*j,"B") for j in range(n)]
    hashes = table + 16*(n+sum(sizes))
    for j,size in enumerate(sizes):
        src = r.ptr(table+16*j+8, optional=True)
        if src is not None and size <= 1:
            yield r.uint(hashes+4*j), r.read(src,"4f") if size else r.text(src+40)


def enhanced_parameters(r, sh):
    info = r.ptr(sh+32)
    buffers, slots = r.read(info, "BB")
    constants = r.ptr(sh+8, optional=True)
    textures = r.ptr(sh+16, optional=True)
    for i in range(r.uint(info+4,"B")):
        name, desc = r.read(info+8+i*8, "II")
        kind = desc & 3
        if kind == 0 and textures is not None:
            slot = (desc >> 2) & 255
            if slot >= slots:
                raise ValueError("Invalid Enhanced texture slot.")
            ref = r.ptr(textures+slot*8, optional=True)
            if ref is not None:
                yield name, r.text(ref+40)
        elif kind == 3 and constants is not None:
            block = (desc >> 2) & 63
            size = desc >> 20
            if block >= buffers or size not in (4,8,12,16):
                continue
            offset = (desc >> 8) & 4095
            values = r.read(r.ptr(constants+block*8)+offset, f"{size//4}f")
            yield name, values + (0.,)*(4-len(values))


def shaders(r, draw, group):
    entries = ET.SubElement(ET.SubElement(draw, "ShaderGroup"), "Shaders")
    read = enhanced_parameters if r.enhanced else legacy_parameters
    for shader in r.pointers(group+16):
        item = ET.SubElement(entries, "Item")
        key = r.uint(shader if r.enhanced else shader+8)
        ET.SubElement(item, "Name").text = NAMES.get(key, f"hash_{key:08x}")
        params = ET.SubElement(item, "Parameters")
        for code, data in read(r, shader):
            name = NAMES.get(code, f"hash_{code:08x}")
            if r.enhanced:
                name = ENHANCED.get(code, name)
            if isinstance(data, str):
                tex = ET.SubElement(params, "Item", name=name, type="Texture")
                ET.SubElement(tex, "Name").text = data
            else:
                ET.SubElement(params, "Item", name=name, type="Vector", **components(data))


def skeleton(r, draw, skel):
    bones = ET.SubElement(ET.SubElement(draw, "Skeleton"), "Bones")
    base = r.ptr(skel+32)
    count = r.uint(skel+94,"H")
    if not 0 < count <= 4096:
        raise ValueError("Invalid vehicle skeleton size.")
    for i in range(count):
        bone = ET.SubElement(bones, "Item")
        start = base + 80*i
        parent = r.uint(start+50,"h")
        if not -1 <= parent < i:
            raise ValueError("Invalid parent joint in vehicle skeleton.")
        val(bone, "ParentIndex", parent)
        val(bone, "Tag", r.uint(start+68,"H"))
        ET.SubElement(bone, "Name").text = r.text(start+56)
        for key, off, fmt in (("Rotation",0,"4f"), ("Translation",16,"3f"), ("Scale",32,"3f")):
            ET.SubElement(bone, key, **components(r.read(start+off,fmt)))


class Geometry(ET.Element):
    """Leave buffers in their original layout until a LOD is chosen."""
    def __init__(self, r, pos, shader):
        super().__init__("Item")
        self.r = r
        self.pos = pos
        val(self, "ShaderIndex", shader)
        size = r.uint(pos+114,"H")
        if size:
            if size > 256:
                raise ValueError("Invalid local joint table.")
            palette = r.read(r.ptr(pos+104),f"{size}H")
            ET.SubElement(self, "BoneIDs").text = ",".join(map(str,palette))

    def arrays(self):
        return streams(self.r,self.pos)


def drawable(r, owner, address):
    draw = ET.SubElement(owner,"Drawable")
    for level, name in enumerate(("High","Medium","Low","VeryLow")):
        lod = r.ptr(address+80+level*8, optional=True)
        if lod is None:
            continue
        tier = ET.SubElement(draw,"DrawableModels"+name)
        for model in r.pointers(lod):
            node = ET.SubElement(tier,"Item")
            val(node,"BoneIndex",r.uint(model+43,"B"))
            val(node,"HasSkin",r.uint(model+41,"B") & 1)
            meshes = ET.SubElement(node,"Geometries")
            for j,pos in enumerate(r.pointers(model+8)):
                meshes.append(Geometry(r,pos,r.uint(r.ptr(model+32)+2*j,"H")))
    return draw


BOUNDS = ("Sphere","Capsule","TaperedCapsule","Box","Geometry","GeometryCurved",
          "Grid","Ribbon","BVH","Surface","Composite","Triangle","Disc","Cylinder",
          "RemovedProbe","Plane")


def physics(r, root):
    group = r.ptr(0xf0,optional=True)
    if group is None:
        return
    lod = r.ptr(group+16,optional=True)
    if lod is None:
        return
    first = ET.SubElement(ET.SubElement(root,"Physics"),"LOD1")
    children = ET.SubElement(first,"Children")
    for child in r.pointers(lod+0xd0,r.uint(lod+0x11e,"B")):
        node = ET.SubElement(children,"Item")
        val(node,"BoneTag",r.uint(child+18,"H"))
        ref = r.ptr(child+160,optional=True)
        if ref is not None:
            drawable(r,node,ref)
    arch = r.ptr(lod+0xd8,optional=True)
    if arch is None:
        return
    bound = r.ptr(arch+32,optional=True)
    if bound is None or r.uint(bound+16,"B") != 10:
        return
    bounds = ET.SubElement(ET.SubElement(first,"Archetype"),"Bounds")
    children = ET.SubElement(bounds,"Children")
    for ref in r.pointers(bound+0x70,r.uint(bound+0xa2,"H"),optional=True):
        node = ET.SubElement(children,"Item")
        if ref is not None:
            kind = r.uint(ref+16,"B")
            node.set("type", BOUNDS[kind] if kind < len(BOUNDS) else "Unknown")
            ET.SubElement(node,"BoxMax",**components(r.read(ref+32,"3f")))
            ET.SubElement(node,"BoxMin",**components(r.read(ref+48,"3f")))


def lights(r, root):
    count = r.uint(0x118,"H")
    if not count:
        return
    base = r.ptr(0x110)
    items = ET.SubElement(root,"Lights")
    for i in range(count):
        pos = base+168*i
        node = ET.SubElement(items,"Item")
        ET.SubElement(node,"Position",**components(r.read(pos+8,"3f")))
        ET.SubElement(node,"Colour",**components(r.read(pos+24,"3B"),"rgb"))
        for key,offset,fmt in (("Direction",116,"3f"),("Tangent",128,"3f"),
                               ("Extent",148,"3f"),("CullingPlane",52,"4f")):
            ET.SubElement(node,key,**components(r.read(pos+offset,fmt)))
        ET.SubElement(node,"VolumeOuterColour",**components(r.read(pos+84,"3B"),"rgb"))
        for key,offset,fmt in (("Flashiness",27,"B"),("Intensity",28,"f"),("Flags",32,"I"),("BoneId",36,"h"),
                               ("Type",38,"B"),("GroupId",39,"B"),("TimeFlags",40,"I"),
                               ("Falloff",44,"f"),("FalloffExponent",48,"f"),
                               ("ShadowBlur",68,"B"),("VolumeIntensity",76,"f"),
                               ("VolumeSizeScale",80,"f"),("LightHash",87,"B"),
                               ("VolumeOuterIntensity",88,"f"),("CoronaSize",92,"f"),
                               ("VolumeOuterExponent",96,"f"),("LightFadeDistance",100,"B"),
                               ("ShadowFadeDistance",101,"B"),("SpecularFadeDistance",102,"B"),
                               ("VolumetricFadeDistance",103,"B"),("ShadowNearClip",104,"f"),
                               ("CoronaIntensity",108,"f"),("CoronaZBias",112,"f"),
                               ("ConeInnerAngle",140,"f"),("ConeOuterAngle",144,"f"),
                               ("ProjectedTextureHash",160,"I")):
            val(node,key,r.uint(pos+offset,fmt))


def read_vehicle(parts, folder, *, texture_pairs=None):
    r = Resource(parts["model.yft"], (162,171))
    root = ET.Element("Fragment")
    address = r.ptr(0x30)
    draw = drawable(r,root,address)
    group = r.ptr(address+16)
    shaders(r,draw,group)
    skeleton(r,draw,r.ptr(address+24))
    physics(r,root)
    lights(r,root)
    textures = Dictionaries(folder)
    embedded = r.ptr(group+8,optional=True)
    if embedded is not None:
        textures.collect(r,embedded,"model.yft")
    for name,data in parts.items():
        if name.endswith(".ytd"):
            dictionary = Resource(data,(13,5))
            if dictionary.enhanced != r.enhanced:
                raise ValueError("Select texture dictionaries from the same edition.")
            textures.collect(dictionary,0,name,companion_of=(texture_pairs or {}).get(name))
            # The next dictionary must not overlap a previous page buffer.
            del dictionary
    textures.finish()
    return root
