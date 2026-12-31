"""Translate opaque GTA V shader inputs while keeping the glTF PBR path separate."""
import math
import re


def scalar(vectors, name):
    item = vectors.get(name, {})
    if not isinstance(item, dict) or "x" not in item:
        return None
    value = float(item["x"])
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"Invalid source {name}")
    return value


def diffuse_constant(material, *, swatches=True):
    """Recognize only explicit opaque GTA swatches, after dictionary lookup."""
    extra = material.get("extras")
    if not isinstance(extra,dict):
        return None
    samplers = extra.get("samplers",{})
    name = samplers.get("diffusesampler") if isinstance(samplers,dict) else None
    if not isinstance(name,str):
        return None
    token = name.casefold().removesuffix(".dds")
    if token == "black":
        return [0.,0.,0.,1.]
    if swatches and re.fullmatch(r"rgba#[0-9a-f]{6}ff",token):
        from gta5_paint import linear
        return [linear(value) for value in bytes.fromhex(token[5:11])]+[1.]
    return None


def resolve_neutral_albedo(material, *, swatches=True):
    """Preserve an absent, explicitly constant GTA diffuse input.

    The converter normally binds a dictionary image, including images
    named for a colour. Only use explicit constant tokens if lookup
    already reported it missing. The missing-file diagnosis stays visible.
    """
    extra = material.get("extras")
    if not isinstance(extra,dict):
        return
    shader = extra.get("sourceShader","")
    if (not shader.startswith("vehicle_") or any(k in shader for k in ("paint","glass","emissive"))
            or material.get("alphaMode","OPAQUE")!="OPAQUE" or "emissiveFactor" in material):
        return
    constant = diffuse_constant(material,swatches=swatches)
    if constant is None:
        return
    binding = extra.get("samplerBindings",{}).get("diffusesampler",{})
    pbr = material.get("pbrMetallicRoughness",{})
    if (binding.get("status")!="missing" or "baseColorTexture" in pbr
            or "baseColorFactor" in pbr or "texture" in binding):
        return
    material.setdefault("pbrMetallicRoughness",{})["baseColorFactor"] = constant
    binding["approximation"] = ("Neutral diffuse constant from the missing sampler. Source surface response retained."
                                if not any(constant[:3]) else "Opaque sRGB colour decoded from the missing sampler.")


def _unpainted(extra):
    selector = extra.get("vectors", {}).get("matDiffuseColor", {})
    try:
        return tuple(float(selector[k]) for k in "xyz") == (2, 5, 5)
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def local_surface_swatches(doc, data):
    """Match an absent neutral input only to an actual flat swatch on the same part."""
    meta = doc.get("extras")
    if (not isinstance(meta, dict) or not meta.get("sourceModel")
            or doc.get("asset", {}).get("generator") != "Vehicle Forge"):
        return {}
    from functools import lru_cache
    from io import BytesIO
    from PIL import Image
    from material_sources import image_bytes
    from gta5_paint import linear

    @lru_cache(maxsize=None)
    def measured(index):
        if type(index) is not int or not 0 <= index < len(doc.get("textures", [])):
            return
        texture = doc["textures"][index]
        src = texture.get("source")
        if type(src) is not int or not 0 <= src < len(doc.get("images", [])):
            return
        image = doc["images"][src]
        if "bufferView" not in image:
            return
        payload, encoding = image_bytes(None, doc, data, image)
        if encoding != "png":
            return
        with Image.open(BytesIO(payload)) as original:
            # Only a true swatch can supply a colour. Never borrow detail.
            if original.width * original.height > 64 * 64:
                return
            rgba = original.convert("RGBA")
            r, g, b, a = rgba.getpixel((0, 0))
            if a != 255 or r != g or r != b or rgba.getcolors(1) is None:
                return
            return r

    candidates, missing = {}, {}
    for i, material in enumerate(doc.get("materials", ())):
        extra = material.get("extras")
        if not isinstance(extra, dict) or not extra.get("sourceShader", "").startswith("vehicle_mesh"):
            continue
        pbr = material.get("pbrMetallicRoughness", {})
        if (material.get("alphaMode", "OPAQUE") != "OPAQUE" or material.get("extensions")
                or "emissiveFactor" in material or "baseColorFactor" in pbr or extra.get("resolvedPaint")):
            continue
        if not _unpainted(extra):
            continue
        name = extra.get("samplers", {}).get("diffusesampler")
        if not isinstance(name, str):
            continue
        token = name.casefold().removesuffix(".dds")
        match = re.fullmatch(r"([a-z_]*?)(black|white|grey|gray)[_0-9]*", token)
        if not match:
            continue
        kind = match[2].replace("gray", "grey")
        link = extra.get("samplerBindings", {}).get("diffusesampler", {})
        if (link.get("status") == "missing" and "texture" not in link and match[1]
                and "baseColorTexture" not in pbr and diffuse_constant(material) is None):
            missing[i] = kind
        if link.get("status") == "bound" and not match[1] and "baseColorTexture" in pbr:
            candidates[i] = kind
    if not candidates or not missing:
        return {}
    result = {}
    materials = doc["materials"]
    # A reusable slot affects every mesh that references it. Require
    # corroborating evidence even if it is shared between parts.
    absent = set()
    for mesh in doc.get("meshes", ()):
        group = {p.get("material") for p in mesh["primitives"]}
        for index in group & missing.keys():
            extra = materials[index]["extras"]
            evidence = set()
            for other in group & candidates.keys():
                peer = materials[other]
                if (missing[index] != candidates[other] or any(extra.get(k) != peer["extras"].get(k)
                        for k in ("sourceShader", "vectors"))):
                    continue
                value = measured(peer["pbrMetallicRoughness"]["baseColorTexture"].get("index"))
                evidence.add(value)
            if not evidence or None in evidence:
                absent.add(index)
            else:
                result.setdefault(index, set()).update(evidence)
    return {i: (linear(next(iter(values))),)*3 + (1.,)
            for i, values in result.items() if len(values) == 1 and i not in absent}



def window_trim_swatches(doc, data):
    """Infer a seal tint only at a physical seam with glass and solid trim.

    Match in mesh-local space. Different drawable slots can share the same
    unresolved dictionary input. Never infer a paint, texture or glass tint.
    """
    meta = doc.get("extras")
    if (not isinstance(meta,dict) or not meta.get("sourceModel") or
            doc.get("asset",{}).get("generator")!="Vehicle Forge"):
        return {}
    import numpy as np
    from glb_geometry import rows
    materials = doc.get("materials", [])
    pending, solids, panes = {}, {}, set()
    for i, material in enumerate(materials):
        extra = material.get("extras")
        if not isinstance(extra,dict):
            continue
        shader = extra.get("sourceShader","")
        mode = material.get("alphaMode","OPAQUE")
        if shader.startswith("vehicle_vehglass") and mode=="BLEND":
            panes.add(i)
            continue
        pbr = material.get("pbrMetallicRoughness",{})
        if (not shader.startswith("vehicle_mesh") or mode!="OPAQUE" or "baseColorTexture" in pbr
                or "emissiveFactor" in material or material.get("extensions")):
            continue
        if not _unpainted(extra):
            continue
        name = extra.get("samplers",{}).get("diffusesampler")
        binding = extra.get("samplerBindings",{}).get("diffusesampler",{})
        if not name or binding.get("status")!="missing" or "texture" in binding:
            continue
        constant = diffuse_constant(material)
        if constant and pbr.get("baseColorFactor",constant)==constant:
            solids[i] = tuple(constant)
        elif not constant and "baseColorFactor" not in pbr:
            pending[i] = name
    if not (pending and solids and panes):
        return {}

    def positions(p):
        return np.asarray(rows(doc,data,p["attributes"]["POSITION"],"VEC3",{5126}))

    def cells(points,origin,step):
        return set(map(tuple,np.rint((points-origin)/step)))

    found = {}
    for mesh in doc.get("meshes",()):
        prims = mesh["primitives"]
        glass = [p for p in prims if p.get("material") in panes]
        fixed = [p for p in prims if p.get("material") in solids]
        if not glass or not fixed:
            continue
        for p in prims:
            idx = p.get("material")
            if idx not in pending:
                continue
            target = materials[idx]["extras"]
            peers = [q for q in fixed if all(materials[q["material"]]["extras"].get(key)==target[key]
                                            for key in ("sourceShader","vectors"))]
            if not peers:
                continue
            points = positions(p)
            for sheet in glass:
                v = positions(sheet)
                # One thousandth of the pane span permits quantisation and the
                # narrow gap between the gasket and pane, independent of units.
                origin, step = v.min(0), np.ptp(v,axis=0).max()/1000
                if not 0 < step < math.inf:
                    continue
                edge = cells(points,origin,step)
                if len(edge & cells(v,origin,step)) < 12:
                    continue
                for peer in peers:
                    if len(edge & cells(positions(peer),origin,step)) >= 12:
                        found.setdefault(idx,set()).add(solids[peer["material"]])

    result = {}
    for i,name in pending.items():
        extra = materials[i]["extras"]
        matches = {colour for j,values in found.items() if pending[j]==name
                   and all(materials[j]["extras"].get(k)==extra.get(k)
                           for k in ("sourceShader","samplers","vectors")) for colour in values}
        if len(matches)==1:
            result[i] = next(iter(matches))
    return result


def _paint_response(material, cfg, slot):
    """Opaque palette paint can have a measured response even without a specular image."""
    extra = material.get("extras")
    if (not isinstance(extra,dict) or not extra.get("resolvedPaint") or
            not extra.get("sourceShader","").startswith("vehicle_paint") or
            material.get("alphaMode","OPAQUE")!="OPAQUE" or material.get("extensions") or
            "emissiveFactor" in material or "_gtaSurface" in material or extra.get("specularTexture") or
            "metallicRoughnessTexture" in material.get("pbrMetallicRoughness",{}) or
            slot in (cfg.get("body_paint") or {}) or material.get("name") in (cfg.get("material_overrides") or {})):
        return None
    # Keep authored metal/roughness controls and retained packed paint maps
    # on their existing path. Their data is not an ordinary specular map.
    edit = cfg.get("material_edits",{}).get(slot,{})
    if (not isinstance(edit,dict) or edit.get("useRoleDefaults") or "metallicFactor" in edit
            or not isinstance(edit.get("textures",{}),dict)
            or "metallicRoughnessTexture" in edit.get("textures",{})):
        return None
    vectors = extra.get("vectors",{})
    response = {}
    fresnel = scalar(vectors,"specularFresnel")
    if fresnel is not None:
        response["fresnel"] = fresnel
    intensity = scalar(vectors,"specularIntensityMult")
    if intensity is None:
        return None
    response["intensity"] = intensity
    if intensity>1:
        response["authoredIntensity"] = True
    spec = extra.get("samplers",{}).get("specsampler")
    if spec:
        response["missingSpecular"] = spec
    return response


def apply_missing_swatches(doc, cfg=None):
    """Apply derived inputs after source hashing, before user edits, on old and new imports."""
    from copy import deepcopy
    meta = doc.get("extras")
    if (not isinstance(meta,dict) or not meta.get("sourceModel") or
            doc.get("asset",{}).get("generator")!="Vehicle Forge"):
        return doc
    result = doc
    trim = getattr(doc,"_trim_swatches",{})
    peers = getattr(doc,"_surface_swatches",{})
    for i,material in enumerate(doc.get("materials",())):
        pbr = material.get("pbrMetallicRoughness",{})
        response = _paint_response(material,cfg or {},str(i))
        edit = (cfg or {}).get("material_edits",{}).get(str(i),{})
        textures = edit.get("textures",{}) if isinstance(edit,dict) else {}
        if not isinstance(textures,dict):
            continue  # Validated with the other material edits.
        replacement = textures.get("baseColorTexture") is not None
        if not response and not replacement and i not in trim and i not in peers and (
                "baseColorTexture" in pbr or "baseColorFactor" in pbr or diffuse_constant(material) is None):
            continue
        overlay = deepcopy(material)
        if response:
            overlay["_gtaSurface"] = response
        elif replacement:
            # A resolved dictionary image supersedes a previously inferred
            # constant. Do not multiply a replacement map by a missing-map tint.
            extra = material.get("extras")
            bindings = extra.get("samplerBindings",{}) if isinstance(extra,dict) else {}
            binding = bindings.get("diffusesampler",{})
            if (binding.get("status") != "missing" or not binding.get("approximation")
                    or "baseColorFactor" not in pbr or pbr["baseColorFactor"] != diffuse_constant(material)):
                continue
            del overlay["pbrMetallicRoughness"]["baseColorFactor"]
        elif i in trim or i in peers:
            if (not isinstance(edit,dict) or "baseColorFactor" in edit or "baseColorTexture" in textures):
                continue
            swatch = trim[i] if i in trim else peers[i]
            overlay.setdefault("pbrMetallicRoughness",{})["baseColorFactor"] = list(swatch)
            overlay["_trimApproximation" if i in trim else "_surfaceApproximation"] = True
        else:
            resolve_neutral_albedo(overlay)
            if "baseColorFactor" not in overlay.get("pbrMetallicRoughness",{}):
                continue
        if result is doc:
            from glb_geometry import GeometryDocument
            result = GeometryDocument(doc,materials=list(doc["materials"]))
        result["materials"][i] = overlay
    return result


def texture_usage(doc):
    """Keep every unresolved slot, even where an opaque colour could be decoded."""
    extra=doc.get("extras",{})
    missing=extra.get("missingTextures",()) if isinstance(extra,dict) else ()
    uses={str(key):{} for key in missing or ()}
    constants=set()
    for i,m in enumerate(doc["materials"]):
        meta=m.get("extras")
        if isinstance(meta,dict):
            refs=meta.get("samplers",{})
            bindings=meta.get("samplerBindings",{})
            if isinstance(refs,dict) and isinstance(bindings,dict):
                for slot,ref in bindings.items():
                    name=refs.get(slot)
                    if not (isinstance(name,str) and isinstance(ref,dict) and ref.get("status")=="missing"):
                        continue
                    if slot=="diffusesampler" and ref.get("approximation"):
                        pbr=m.get("pbrMetallicRoughness",{})
                        if ("baseColorTexture" not in pbr and "baseColorFactor" in pbr and
                                pbr["baseColorFactor"]==diffuse_constant(m)):
                            constants.add(i)
                    if name in uses or slot in ("diffusesampler","specsampler","bumpsampler","detailsampler"):
                        uses.setdefault(name,{}).setdefault(slot,[]).append(i)
        spec=m.get("_gtaSurface",{}).get("missingSpecular")
        if spec:
            indices=uses.setdefault(spec,{}).setdefault("specsampler",[])
            if i not in indices:
                indices.append(i)
    decoded={name for name,slots in uses.items()
             if name.casefold().startswith("rgba#") and slots.keys()=={"diffusesampler"}
             and set(slots["diffusesampler"])<=constants}
    return uses,constants,decoded


def replacement_inputs(doc, uses):
    """Report the *actual* reduced material inputs. Do not claim a recovered source image."""
    if doc.get("asset",{}).get("generator")!="Vehicle Forge":
        return {}
    result = {}
    for name,slots in uses.items():
        covered = []
        for slot,indices in slots.items():
            for i in indices:
                m = doc["materials"][i]
                extra = m.get("extras",{})
                pbr = m.get("pbrMetallicRoughness",{})
                kind = str(extra.get("sourceShader","")) if isinstance(extra,dict) else ""
                if not kind.startswith("vehicle_"):
                    continue
                source = ""
                if slot=="diffusesampler" and "baseColorTexture" not in pbr and "baseColorFactor" in pbr:
                    if "glass" in kind and m.get("alphaMode")=="BLEND":
                        source = "Estimated neutral glass and opacity"
                    elif extra.get("resolvedPaint") and m.get("alphaMode","OPAQUE")=="OPAQUE":
                        source = "Source palette without surface detail"
                elif slot=="specsampler":
                    if "glass" in kind or "emissive" in kind:
                        source = "Estimated highlight from material roughness"
                    elif "map" not in m.get("_gtaSurface",{}) and any(
                            scalar(extra.get("vectors",{}),key) is not None
                            for key in ("specularIntensityMult","reflectivePower","specularFresnel")):
                        source = "Source reflection parameters without a specular map"
                elif slot=="bumpsampler" and not m.get("normalTexture"):
                    source = "Surface normals without bump detail"
                if source:
                    covered.append(dict(slot=slot,material=i,input=source))
        if covered and len(covered)==sum(map(len,slots.values())):
            result[name] = covered
    return result


def unresolved_maps(doc,names):
    if not names:
        return []
    uses,_,decoded=texture_usage(doc)
    reduced=replacement_inputs(doc,uses)
    return [name for name in names if name not in decoded and name not in reduced]


def resolve_surfaces(doc):
    # Only the transient print recipe may claim to have composited a material.
    # An external GLB cannot override an edit or redirect a picker with these.
    for material in doc.get("materials", ()):
        for private in ("_liveryPaint", "_liveryChoice", "_liveryBase", "_paintEdit", "_wheelCoating"):
            material.pop(private, None)
    meta = doc.get("extras")
    if (not isinstance(meta, dict) or not meta.get("sourceModel")
            or doc.get("asset", {}).get("generator") != "Vehicle Forge"):
        return
    # Older conversions recorded the specular sampler name but only embedded
    # diffuse and bump inputs. Recover a map only from this same dictionary.
    embedded = {}
    materials = doc.get("materials", [])
    for material in materials:
        extra = material.get("extras")
        if not isinstance(extra,dict):
            continue
        samplers = extra.get("samplers", {})
        pbr = material.get("pbrMetallicRoughness", {})
        for key, ref in (("diffusesampler",pbr.get("baseColorTexture")),
                         ("specsampler",extra.get("specularTexture"))):
            name = samplers.get(key)
            if name and ref:
                embedded.setdefault(name,set()).add(ref["index"])
    for material in materials:
        extra = material.get("extras")
        if not isinstance(extra, dict):
            continue
        # Old projects fingerprint the normalized source including material data.
        # Apply newly supported swatches through the edit overlay on these imports.
        resolve_neutral_albedo(material,swatches=False)
        kind = extra.get("sourceShader","")
        if (not kind.startswith("vehicle_") or any(k in kind for k in ("paint","glass","emissive"))
                or "emissiveFactor" in material or material.get("alphaMode")=="BLEND"):
            continue
        vectors = extra.get("vectors",{})
        samplers = extra.get("samplers",{})
        spec = samplers.get("specsampler")
        ref = extra.get("specularTexture")
        if not ref and spec and len(embedded.get(spec,())) == 1:
            ref = {"index":next(iter(embedded[spec]))}
        if ref and (type(ref["index"]) is not int or not 0 <= ref["index"] < len(doc.get("textures",()))):
            raise ValueError("Invalid source specular texture index")
        intensity = scalar(vectors,"specularIntensityMult")
        reflection = scalar(vectors,"reflectivePower")
        fresnel = scalar(vectors,"specularFresnel")
        power = scalar(vectors,"specularFalloffMult")
        pbr = material.setdefault("pbrMetallicRoughness",{})
        if power and pbr.get("roughnessFactor")==.65:
            pbr["roughnessFactor"] = (2/(power+2))**.25
        elif (power is None and kind in ("vehicle_tire","vehicle_tyre")
              and isinstance(extra.get("resolvedPaint"),dict)
              and extra["resolvedPaint"].get("channel")==3
              and pbr.get("roughnessFactor")==.65 and "metallicRoughnessTexture" not in pbr
              and ref and reflection is not None and reflection>0
              and doc.get("asset",{}).get("generator")=="Vehicle Forge"):
            # A wheel paint selector + specular image identifies the coated part
            # of the tyre shader. Only replace the converter's unqualified default.
            # Keep its original palette, linear specular mask and metallic input.
            from material_edits import PRESETS
            pbr["roughnessFactor"] = PRESETS["paint"][1]
            material["_wheelCoating"] = True
        surface = {}
        if ref:
            surface["map"] = ref
        elif spec:
            surface["missingSpecular"] = spec
        if intensity is not None:
            surface["intensity"] = intensity
        if reflection is not None:
            surface["reflection"] = reflection
        if fresnel is not None:
            surface["fresnel"] = fresnel
        mask = vectors.get("specMapIntMask")
        if isinstance(mask,dict) and all(k in mask for k in "xyz"):
            weights = [float(mask[k]) for k in "xyz"]
            if not all(math.isfinite(x) for x in weights):
                raise ValueError("Invalid source specular mask")
            surface["mask"] = weights
        if material.get("normalTexture"):
            bump = scalar(vectors,"bumpiness")
            if bump is not None:
                surface["bumpiness"] = bump
        if surface or material.get("normalTexture"):
            material["_gtaSurface"] = surface


def native_surface(surface, roughness):
    """Return reflected constants and optional linear data for a missing map."""
    params = {}
    # reflectivePower is the strength of the source environment term.
    # It cannot also be used as the native Fresnel parameter.
    fresnel = surface.get("fresnel")
    if fresnel is not None:
        params["fresnel"] = (fresnel,)
    if "bumpiness" in surface:
        params["bumpiness"] = (surface["bumpiness"],)
    if "map" in surface:
        # Keep all texels, even when the diffuse map is entirely black.
        # Apply the scalar only once in the native dot product.
        mask = surface.get("mask",(1,0,0))
        params["specMapIntMask"] = tuple(x*surface.get("intensity",1) for x in mask)
        return params, None
    # A missing specular map must not turn a dielectric into a metal or
    # suppress an authored highlight. Use the available source scalars.
    value = surface.get("intensity",surface.get("reflection",surface.get("fresnel")))
    if value is None:
        return params, None
    if surface.get("authoredIntensity"):
        # A normalized BC5 texel cannot carry values above one. The reflected
        # specular dot product can. Use one in R so the gain is applied once.
        params["specMapIntMask"] = (value, 0., 0.)
        return params, (1., roughness)
    return params, (min(value,1),roughness)


def normal_xy(data):
    """Pack conventional RGB normals or alpha/green normals as linear BC5 input."""
    from io import BytesIO
    from PIL import Image, ImageStat
    with Image.open(BytesIO(data)) as image:
        r,g,b,a = image.convert("RGBA").split()
    if r.getextrema() in ((255,255),(0,0)) and a.getextrema()[0] != a.getextrema()[1]:
        r = a
    else:
        # Transparent atlas padding is frequently black. Only covered pixels
        # describe normals. BC5 has no alpha, so encode zero XY in empty texels.
        covered = a.point(lambda value: 255 if value else 0)
        if not covered.getbbox() or ImageStat.Stat(b,covered).mean[0] < 128:
            return None
        if a.getextrema()[0] == 0:
            flat = Image.new("L",r.size,128)
            r,g = (Image.composite(channel,flat,covered) for channel in (r,g))
    output = BytesIO()
    Image.merge("RGBA",(r,g,Image.new("L",r.size,0),Image.new("L",r.size,255))).save(output,"PNG",compress_level=1)
    return output.getvalue()
