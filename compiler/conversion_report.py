"""Trace exported drawable sections and reflected native materials into a local sidecar."""
import json
import math
import struct
from collections import Counter, defaultdict

from glb_geometry import entry
from native_materials import parameter_hash
from reference_data import texture_name_hash
from native_palette import MASK_STRIDE


# Parameters already used by the material writer. Unknown reflection keys stay numeric.
PARAMETERS = {f"{parameter_hash(name):08x}": name for name in (
    "bumpiness", "fresnel", "specMapIntMask", "emissiveMultiplier", "emissiveColorMultiplier", "emissiveGammaExponent")}
DIFFUSE = "c8e8c282"
SPECULAR = "c6f46e79"
NORMAL = "1e77bf4c"
EMISSION = "8e0d63ee"


def _material(source):
    """Keep authoring evidence separate from filtered samplers and generated LED variants."""
    result = {key: value for key, value in source.items() if key not in ("extras", "_lightMask")}
    if "_lightMask" in source:
        result["customLightMask"] = True
    extra = source.get("extras")
    if not isinstance(extra, dict):
        return result
    for key in ("sourceShader", "sourceShaderIndex", "samplers", "samplerBindings",
                "vectors", "resolvedPaint", "specularTexture"):
        if key in extra and (key not in {"samplers", "vectors"} or isinstance(extra[key], dict)):
            result[key] = extra[key]
    return result


def _check_links(material, appearance):
    pbr = material.get("pbrMetallicRoughness", {})
    for key, ref in (("baseColorTexture", pbr.get("baseColorTexture")),
                     ("metallicRoughnessTexture", pbr.get("metallicRoughnessTexture")),
                     ("normalTexture", material.get("normalTexture")),
                     ("opacityTexture", material.get("_glassCoverage")),
                     ("emissiveTexture", material.get("emissiveTexture")),
                     ("specularTexture", material.get("_gtaSurface", {}).get("map"))):
        if ref is None:
            continue
        try:
            texture = entry(appearance["textures"], ref["index"])
            entry(appearance["images"], texture["source"])
            if "sampler" in texture:
                entry(appearance["samplers"], texture["sampler"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"{material.get('name')}: invalid {key} image or sampler reference") from exc


def _unresolved(source, effective):
    """Only credit conversions for which there is evidence in the intermediate material."""
    pbr = effective.get("pbrMetallicRoughness", {})
    surface = effective.get("_gtaSurface", {})
    channels = {"diffusesampler": pbr.get("baseColorTexture"),
                "specsampler": surface.get("map"), "bumpsampler": effective.get("normalTexture")}
    detail = source.get("samplerBindings", {}).get("detailsampler", {})
    if detail.get("target") == "normalTexture" and effective.get("normalTexture"):
        channels["detailsampler"] = effective["normalTexture"]
        channels.pop("bumpsampler")
        if detail.get("approximation"):
            yield detail["approximation"]
    for name, texture in source.get("samplers", {}).items():
        if texture and not channels.get(name):
            yield f"{name}: {texture} has no verified direct binding"
    fields = {"specularIntensityMult": "intensity", "specularFresnel": "fresnel",
              "reflectivePower": "reflection", "specMapIntMask": "mask", "bumpiness": "bumpiness"}
    for name in source.get("vectors", {}):
        if name == "matDiffuseColor" and "resolvedPaint" in source:
            continue
        if fields.get(name) not in surface:
            yield f"{name}: no verified direct scalar mapping"
    if "occlusionTexture" in source:
        yield "occlusionTexture: no independent binding"
    for extension in source.get("extensions", {}):
        if extension != "KHR_materials_emissive_strength":
            yield f"{extension}: no exact native scalar mapping"


def _constants(f, shader, descriptors):
    if not descriptors:
        return {}
    block = f.ptr(shader+8)
    buffers = sorted({c["buffer"] for c in descriptors})
    values = {}
    for c in descriptors:
        start = f.ptr(block + 8*buffers.index(c["buffer"])) + c["offset"]
        raw = struct.unpack_from(f"<{c['count']}f", f.v, start)
        key = PARAMETERS.get(c["hash"], c["hash"])
        # Some unknown template words need not be finite float constants.
        if not all(map(math.isfinite, raw)):
            if c["hash"] in PARAMETERS:
                raise ValueError(f"Nonfinite native parameter {key}")
            raw = f.v[start:start+4*c["count"]].hex()
        values[key] = raw
    return values


def _template(f, donor):
    shader = donor["record_off"]
    textures = {}
    if donor["textures"]:
        slots = f.ptr(shader+16)
        for t in donor["textures"]:
            obj = f.ptr(slots+8*t["param"])
            key = texture_name_hash(f,obj)
            textures[t["param_hash"]] = f"{key:08x}"
    return dict(shader=donor["name_hash"], textures=textures,
                parameters=_constants(f, shader, donor["constants"]))


def _owned_textures(f, textures):
    """Independently verify that generated shader objects occur in the embedded dictionary."""
    dictionary = f.ptr(f.group+8)
    hashes, pointers = f.ptr(dictionary+32), f.ptr(dictionary+48)
    count, = struct.unpack_from("<H", f.v, dictionary+56)
    actual = {f.ptr(pointers+8*i): struct.unpack_from("<I", f.v, hashes+4*i)[0]
              for i in range(count)}
    if count != len(textures) or actual != {p: h for h, p in textures.values()}:
        raise ValueError("Compiled texture dictionary does not match generated textures")
    return {p: name for name, (_, p) in textures.items()}


def _generated(f, shader, donor, template, owned, auxiliary=None, layered=False, signal=None):
    family = f"{struct.unpack_from('<I', f.v, shader)[0]:08x}"
    original = donor["record_off"]
    info, old = f.ptr(shader+32), f.ptr(original+32)
    length = 8+8*f.v[old+4]
    if family != template["shader"] or f.v[info:info+length] != f.v[old:old+length]:
        raise ValueError("Native shader or reflection table differs from selected template")
    slots, previous = f.ptr(shader+16), f.ptr(original+16)
    bindings, neutral = {}, {}
    for t in donor["textures"]:
        offset = 8*t["param"]
        obj = f.ptr(slots+offset)
        if auxiliary and t["param_hash"] in auxiliary:
            if obj != auxiliary[t["param_hash"]]:
                raise ValueError("Unexpected native overlay on generated surface")
            neutral[t["param_hash"]] = f"{texture_name_hash(f,obj):08x}"
        elif obj in owned:
            bindings[t["param_hash"]] = owned[obj]
        elif obj != f.ptr(previous+offset):
            raise ValueError("Native sampler references an unknown texture")
    required = {DIFFUSE}
    from native_finishes import COLOUR, SPECULAR as SPEC_PAIR, NORMAL as NORMAL_PAIR
    if layered or (family=="476ac73a" and (SPEC_PAIR | NORMAL_PAIR) & bindings.keys()):
        for pair in (COLOUR, SPEC_PAIR, NORMAL_PAIR):
            required.update(pair)
            if len({bindings.get(key) for key in pair}) != 1:
                raise ValueError("Mismatched layered vehicle texture")
    elif family == "476ac73a":
        required.update(template["textures"].keys() & {"346394ea", "7d4f12e2"})
    else:
        required.add(SPECULAR)
    if family == "412da645" or (family in {"fa9cc069", "5a693bbe", "29648098"} and NORMAL in template["textures"]):
        required.add(NORMAL)
    if family in {"5a693bbe","29648098"}:
        required.add(EMISSION)
    if family=="29648098":
        pair = bindings.get(DIFFUSE), bindings.get(EMISSION)
        expected = tuple(owned[p] for p in signal) if signal is not None else (pair[0], pair[0])
        if pair != expected:
            raise ValueError("Switched lamp samplers do not match the generated lens and emission masks")
    if missing := required - bindings.keys():
        raise ValueError(f"Missing generated texture or unexpected donor inheritance: {sorted(missing)}")
    values = _constants(f, shader, donor["constants"])
    required_params = {"412da645": {"fresnel", "specMapIntMask", "bumpiness"},
                       "5a693bbe": {"emissiveMultiplier", "emissiveColorMultiplier"}}
    if NORMAL in required:
        required_params.setdefault(family, set()).add("bumpiness")
    if missing := required_params.get(family, set()) - values.keys():
        raise ValueError(f"Missing native shader parameters: {sorted(missing)}")
    if family == "5a693bbe" and tuple(values["emissiveColorMultiplier"]) != (1., 1., 1.):
        raise ValueError("Unexpected second colour multiplier on an imported emission sampler")
    if family in {"5a693bbe","29648098"} and "emissiveGammaExponent" in template["parameters"]:
        if tuple(values.get("emissiveGammaExponent", ())) != (1., 1., 1.):
            raise ValueError("Unexpected second transfer curve on sRGB emission")
    changed = {k: v for k, v in values.items() if v != template["parameters"][k]}
    return dict(shader=family, generatedTextures=bindings, neutralAuxiliary=neutral, changedParameters=changed,
                inheritedTextures={k:v for k,v in template["textures"].items() if k not in bindings and k not in neutral})


class ConversionReport:
    def __init__(self, doc, appearance, *, assembly=None, source_materials=None):
        self.doc = doc
        self.bindings = getattr(assembly, "bindings", {})
        corners = getattr(assembly, "diagnostics", None) or {}
        self.wheel_joints = {(p["node"], p["primitive"]): p["joint"] for c in corners.values()
                             for p in c.get("primitives", ())}
        self.assignments = {}
        self.primitives = {}
        for i, mesh in enumerate(doc["meshes"]):
            indices = mesh.get("_source_primitives", range(len(mesh["primitives"])))
            for index, prim in zip(indices, mesh["primitives"], strict=True):
                self.primitives[i, index] = prim
        inputs = [_material(m) for m in (source_materials if source_materials is not None else doc["materials"])]
        decisions = []
        for i, (material, row) in enumerate(zip(appearance["materials"], appearance["automotive"], strict=True)):
            _check_links(material, appearance)
            effective = _material(material)
            source = inputs[i] if i < len(inputs) else effective
            decision = dict(classification=row, unresolved=list(_unresolved(source, effective)))
            if i >= len(inputs) or source != effective:
                decision["effectiveInput"] = effective
            decisions.append(decision)
        self.data = dict(schema=1, sourceMaterials=inputs, decisions=decisions, tiers={},
                         samplerRoles={DIFFUSE:"diffuse", NORMAL:"normal", SPECULAR:"specular", EMISSION:"emission"},
                         textures=appearance.get("textures", []), images=appearance.get("images", []),
                         samplers=appearance.get("samplers", []),
                         inheritance="Start with the listed donor template. Apply generatedTextures and "
                                     "changedParameters. Equal values are stored once on the template.")
        if corners:
            self.data["wheelCorners"] = corners

    def _level(self, writer, model, bones, seen):
        f = writer.f
        count, = struct.unpack_from("<H", f.v, model+16)
        geometry, materials, masks = (f.ptr(model+offset) for offset in (8, 32, 40))
        triangles = Counter()
        assignments = defaultdict(set)
        sections = []
        for i in range(count):
            geom = f.ptr(geometry+8*i)
            if geom in seen:
                raise ValueError("Repeated native geometry reference")
            seen.add(geom)
            native, = struct.unpack_from("<H", f.v, materials+2*i)
            start = masks+i*MASK_STRIDE
            mask = f.v[start:start+MASK_STRIDE]
            if geom not in writer.section_sources:
                if native >= writer.slot_base or writer.retained_sections.get(geom) != native:
                    raise ValueError("Geometry has no source primitive or retained donor assignment")
                joints = [name for j, name in bones.items() if mask[j//8] & (1 << (j%8))]
                sections.append(dict(retainedDonor=True, nativeSlot=native, joints=joints))
                continue
            node, index, source, slot, joint, vertices, faces = writer.section_sources[geom]
            if joint not in bones or not mask[joint//8] & (1 << (joint%8)):
                raise ValueError("Native section joint is absent from the skeleton or section mask")
            n = self.doc["nodes"][node]
            mesh = n["mesh"]
            prim = self.primitives[mesh, index]
            if (source != prim["material"] or not 0 <= slot < len(self.data["decisions"])
                    or native != writer.slot_base+slot):
                raise ValueError("Native section material does not match the source assignment")
            attrs = prim["attributes"]
            size = self.doc["accessors"][attrs["POSITION"]]["count"]
            for name, accessor in attrs.items():
                if self.doc["accessors"][accessor]["count"] != size:
                    raise ValueError(f"Mesh {mesh} primitive {index}: {name} has a different vertex count")
                if name.startswith("TEXCOORD_") and name not in {f"TEXCOORD_{k}" for k in range(4)}:
                    raise ValueError(f"Unsupported UV channel {name}")
            key = node, index
            if key in self.wheel_joints and bones[joint] != self.wheel_joints[key]:
                raise ValueError(f"Incorrect wheel joint for primitive {key}")
            # The encoder verifies the winding, positions and opposite normals
            # of generated backs against the very same section before encoding.
            backs = getattr(writer, "section_backs", {}).get(geom, 0)
            if type(backs) is not int or not 0 <= 2 * backs <= faces:
                raise ValueError("Invalid generated backface count")
            triangles[key] += faces - backs
            expected = self.doc["accessors"][prim.get("indices", attrs["POSITION"])]["count"]//3
            if triangles[key] > expected:
                raise ValueError(f"Source primitive {key} emitted more than once")
            assignments[key].add(slot)
            sections.append(dict(node=node, nodeName=n.get("name"), mesh=mesh,
                                 meshName=self.doc["meshes"][mesh].get("name"), primitive=index,
                                 sourceMaterial=source, attributes=attrs, decision=slot, nativeSlot=native,
                                 joint=bones[joint], vertices=vertices, triangles=faces,
                                 **({"generatedBackfaces": backs} if backs else {})))
        if missing := self.bindings.keys() - assignments.keys():
            raise ValueError(f"Missing imported wheel primitives: {sorted(missing)}")
        for key, slots in assignments.items():
            # A distant level can omit small sections but cannot substitute a different material.
            if not slots <= self.assignments.setdefault(key, slots):
                raise ValueError(f"Material assignments differ across LODs for primitive {key}")
        return sections

    def record(self, tier, writer, reference, compiler):
        f = writer.f
        shaders = reference["drawable"]["shaders"]
        bones = {b["index"]: b["name"] for b in reference["drawable"]["skeleton"]}
        count, = struct.unpack_from("<H", f.v, f.group+24)
        if count != writer.slot_base+len(self.data["decisions"]) or writer.slot_base != len(shaders):
            raise ValueError("Native shader count differs from the donor and generated materials")
        table = f.ptr(f.group+16)
        owned = _owned_textures(f, compiler.textures)
        templates, materials, levels = {}, [], {}
        slots = {s["record_off"]: i for i, s in enumerate(shaders)}
        shared = {}
        for i, (decision, donor) in enumerate(zip(self.data["decisions"], compiler.templates, strict=True)):
            native = writer.slot_base+i
            shader = f.ptr(table+8*native)
            slot = (shared.setdefault(donor["record_off"],-1-len(shared))
                    if donor.get("sharedTemplate") else slots[donor["record_off"]])
            if slot not in templates:
                templates[slot] = _template(f, donor)
                if slot<0:
                    templates[slot]["sourceFingerprint"] = donor["sharedTemplate"]
            actual = _generated(f, shader, donor, templates[slot], owned,
                                getattr(compiler,"auxiliary",{}), i in getattr(compiler,"surface_slots",()),
                                getattr(compiler,"signal_inputs",{}).get(i))
            if actual["shader"] != decision["classification"]["shader"]:
                actual["substitution"] = "Requested native family unavailable on this LOD"
            materials.append(dict(nativeSlot=native, template=slot, **actual))
        seen = set()
        for lod in range(4):
            field = f.draw+80+8*lod
            if struct.unpack_from("<Q", f.v, field)[0]:
                model = f.ptr(f.ptr(f.ptr(field)))
                sections = self._level(writer, model, bones, seen)
                for section in sections:
                    slot = section["nativeSlot"]
                    if section.get("retainedDonor") and slot not in templates:
                        templates[slot] = _template(f, shaders[slot])
                levels[lod] = sections
        if (writer.section_sources.keys() | writer.retained_sections.keys()) - seen:
            raise ValueError("Generated or retained geometry missing from native drawable")
        self.data["tiers"][tier] = dict(templates=templates, materials=materials, levels=levels)

    def save(self, path):
        path.write_text(json.dumps(self.data, indent=2, allow_nan=False)+"\n", encoding="utf-8")
