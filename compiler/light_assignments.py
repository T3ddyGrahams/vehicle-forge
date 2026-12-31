"""Source primitive/island lighting edits. No game inputs or UI dependencies."""
import base64
import hashlib
import json
import math
from io import BytesIO

import numpy as np
from vehicle_lighting import array, islands

FUNCTIONS = dict(daytime="Daytime running", low="Headlights", high="High beam",
                 tail="Taillights", brake="Brake", front="Front indicators",
                 rear="Rear indicators", side="Side indicators", reverse="Reverse", fog="Fog")
MASKS = ("Solid", "Source emission", "Neutral highlights", "Custom PNG", "Native switch", "Base color texture")


def fingerprint(doc, blob):
    h = hashlib.sha256(blob)
    h.update(json.dumps(doc, sort_keys=True, separators=(",",":")).encode())
    digest = h.hexdigest()
    # Temporary wheel instances do not change authored surface identities.
    # This pair lives only on a trusted GeometryDocument. Never accept a
    # fingerprint field supplied by glTF, or reuse it after an edit.
    identity = getattr(doc,"_wheel_identity",None)
    return identity[1] if identity and digest==identity[0] else digest


def primitives(doc, cfg):
    def visit(i):
        node=doc["nodes"][i]
        if "mesh" in node and i not in cfg.get("ground_planes",()):
            for j,prim in enumerate(doc["meshes"][node["mesh"]]["primitives"]):
                yield (i,j),prim
        for child in node.get("children",()):
            yield from visit(child)
    for i in doc["scenes"][doc.get("scene",0)]["nodes"]:
        yield from visit(i)


def triangles(doc, blob, prim):
    if "indices" in prim:
        return array(doc,blob,prim["indices"]).reshape(-1,3)
    return np.arange(doc["accessors"][prim["attributes"]["POSITION"]]["count"]).reshape(-1,3)


def custom_image(encoded):
    from PIL import Image
    if not isinstance(encoded,str) or len(encoded)>12*1024*1024:
        raise ValueError("Use a mask under 9 MiB")
    data=base64.b64decode(encoded,validate=True)
    with Image.open(BytesIO(data),formats=["PNG"]) as im:
        if max(im.size)>4096 or im.is_animated:
            raise ValueError("Use a still PNG up to 4096 x 4096")
        im.load()
    return data


def resolve(doc,blob,cfg,*,source_doc=None):
    # Fingerprint the import as before, but bind to its current edited materials.
    state=cfg.get("lighting")
    if not state:
        return {}
    if state.get("version")!=1 or state.get("source")!=fingerprint(doc if source_doc is None else source_doc,blob):
        raise ValueError("Lighting source changed. Review or reset Lighting before compiling.")
    changes=state["changes"]
    found=set()
    result={}
    for pair,prim in primitives(doc,cfg):
        key="%s:%s"%pair
        edits={k:v for k,v in changes.items() if k==key or k.startswith(key+":")}
        if not edits:
            continue
        if source_doc is not None and isinstance(doc.get("extras"), dict) and doc["extras"].get("liveryLinks"):
            # Never transfer a source lamp edit to the next active kit variant.
            node, index = pair
            mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
            source = source_doc["meshes"][source_doc["nodes"][node]["mesh"]]
            def original(m):
                return m.get("_source_primitives", range(len(m["primitives"])))[index]
            if original(mesh) != original(source):
                raise ValueError("Lighting refers to a different livery component. Review "+key)
        if "material" not in prim:
            raise ValueError("Lighting needs a source material on "+key)
        idx=prim["material"]
        mat=doc["materials"][idx]
        for sub,ids in islands(triangles(doc,blob,prim)).items():
            region=f"{key}:{sub}"
            name=region if region in edits else key
            if name not in edits:
                continue
            found.add(name)
            item=edits[name]
            if item.get("role")!="ignore":
                rgb=item.get("color",[])
                strength=item.get("strength")
                if (item.get("role") not in FUNCTIONS or item.get("mask") not in MASKS or
                    len(rgb)!=3 or not all(0<=c<=1 for c in rgb) or not isinstance(strength,(int,float))
                    or not math.isfinite(strength) or not 0<=strength<=100):
                    raise ValueError("Invalid lighting edit at "+name)
                if item["mask"] not in ("Solid","Native switch") and "TEXCOORD_0" not in prim["attributes"]:
                    raise ValueError("Lighting mask needs UVs at "+name)
                if item["mask"]=="Source emission" and "emissiveTexture" not in mat:
                    raise ValueError("No source emissive map at "+name)
                if item["mask"] in ("Neutral highlights","Base color texture") and "baseColorTexture" not in mat.get("pbrMetallicRoughness",{}):
                    raise ValueError("No base color map at "+name)
            result[region]=(pair,idx,ids,item)
        if key in edits:
            found.add(key)
    if found!=set(changes):
        raise ValueError("Missing lighting component. Reset the stale assignment.")
    return result


def masked_sources(edits):
    """Keep author-selected maps through the original material's sampler pass."""
    return {idx for _,idx,_,item in edits.values()
            if item.get("role")!="ignore" and item.get("mask")=="Source emission"}


def unbound_assignments(manual, mapping):
    """Report explicit lens-only edits rather than implying native switching."""
    for key,(pair,_,ids,item) in manual.items():
        if item["role"]=="ignore":
            continue
        owners=mapping.get(pair,{})
        if any(vertex not in owners for vertex in ids):
            yield key


def apply_edits(appearance, edits, slots, white, joints):
    rows,materials=appearance["automotive"],appearance["materials"]
    variants={}
    for pair,idx,ids,item in edits.values():
        for vertex in ids:
            slots.get(pair,{}).pop(vertex,None)
            if item["role"]=="ignore":
                joints.get(pair,{}).pop(vertex,None)
        if item["role"]=="ignore":
            continue
        key=idx,json.dumps(item,sort_keys=True)
        if key not in variants:
            row=rows[idx]
            if row["role"]=="glass":
                raise ValueError("Select the emitter behind the glass, not its transparent cover")
            mat=dict(materials[idx])
            ext=dict(mat.get("extensions",{}))
            ext["KHR_materials_emissive_strength"]={"emissiveStrength":item["strength"]}
            rgb=item["color"]
            mat.update(extensions=ext,emissiveFactor=rgb)
            if item["mask"]=="Base color texture":
                ref=mat.get("pbrMetallicRoughness",{}).get("baseColorTexture")
                if not ref:
                    raise ValueError("The chosen base color map was lost before lamp conversion.")
                mat["emissiveTexture"]=ref
            elif item["mask"]!="Source emission":
                mat.pop("emissiveTexture",None)
            elif "emissiveTexture" not in mat:
                raise ValueError("The chosen source emission map was lost before lamp conversion.")
            if item["mask"]=="Custom PNG":
                custom_image(item["png"])
                mat["_lightMask"]=item["png"]
            slot=variants[key]=len(rows)
            if item["role"] in ("low","high","daytime") and min(rgb)>0 and len(set(rgb))==1:
                white.add(slot)
            materials.append(mat)
            rows.append(dict(row,role="light",shader="5a693bbe",emission=rgb,
                             ledAtlas=item["mask"]=="Neutral highlights",notes=list(row["notes"])))
        slots.setdefault(pair,{}).update(dict.fromkeys(ids,variants[key]))
    return slots


def mapped_texture(source,doc,blob,ref):
    from material_sources import image_bytes
    image=doc["images"][doc["textures"][ref["index"]]["source"]]
    return image_bytes(source,doc,blob,image)[0]


def led_coverage(values):
    """Use bright neutral texels to select geometry, including narrow chips."""
    return values.mean()>=32 and (values>=96).mean()>=.1


def filter_atlas(source,doc,blob,rows,regions):
    """Measure neutral coverage on each front island in its own UV domain."""
    from complex_drawable import material_uv
    from glb_geometry import primitive_streams
    from PIL import Image
    by_material={}
    for key,(idx,side,ids,*_) in regions.items():
        if not any(rows[idx]["emission"]):
            by_material.setdefault(idx,[]).append(key)
    for idx,keys in by_material.items():
        mat=doc["materials"][idx]
        pbr=mat.get("pbrMetallicRoughness",{})
        ref=pbr.get("baseColorTexture")
        if not ref:
            continue
        def drop():
            for k in keys:
                regions.pop(k,None)
        if (len(set(pbr.get("baseColorFactor",[1]*4)[:3]))!=1 or
                mat.get("alphaMode","OPAQUE")!="OPAQUE" or
                not {"left","right"} <= {regions[k][1] for k in keys}):
            drop()
            continue
        from native_materials import led_mask
        from complex_drawable import compatible_samplers
        material,_=compatible_samplers(mat,rows[idx])
        image=mapped_texture(source,doc,blob,ref)
        with Image.open(BytesIO(led_mask(image))) as mask:
            channel=np.asarray(mask.getchannel("R"))
            sampled={}
            for key in keys:
                i,j,_=map(int,key.split(":"))
                if (i,j) not in sampled:
                    prim=doc["meshes"][doc["nodes"][i]["mesh"]]["primitives"][j]
                    streams=primitive_streams(doc,blob,prim)[3]
                    uv=np.asarray(material_uv(material,streams)["TEXCOORD_0"])
                    xy=((uv%1)*mask.size).astype(int)
                    sampled[i,j]=channel[xy[:,1],xy[:,0]]
                values=sampled[i,j][regions[key][2]]
                if not led_coverage(values):
                    del regions[key]



def filter_emissive_regions(source, doc, blob, rows, regions, white, overrides, *, strips=(), qualified=None):
    """Qualify neutral front emission using precisely the selected source UVs."""
    from complex_drawable import material_uv
    from glb_geometry import primitive_streams
    from material_pixels import neutral_emission
    from native_materials import neutral_map
    from PIL import Image
    images = {}
    for key, (idx, side, ids, *flags) in list(regions.items()):
        row = rows[idx]
        mat = doc["materials"][idx]
        ref = mat.get("emissiveTexture")
        rgb = mat.get("emissiveFactor", [0]*3)
        if (not ref or row["role"] != "light" or row.get("authoredEmission") or row["name"] in overrides
                or min(rgb) <= 0 or len(set(rgb)) != 1):
            continue
        tex = ref["index"]
        if tex not in images:
            raw = mapped_texture(source, doc, blob, ref)
            with Image.open(BytesIO(raw)) as im:
                images[tex] = (neutral_map(raw), im.convert("RGBA"))
        neutral, image = images[tex]
        if neutral:
            if qualified is not None:
                qualified.add(key)
            continue  # Existing global correction remains valid.
        white.discard(idx)  # Mixed atlases require isolated material variants.
        i,j,_ = map(int,key.split(":"))
        prim = doc["meshes"][doc["nodes"][i]["mesh"]]["primitives"][j]
        try:
            streams = primitive_streams(doc,blob,prim)[3]
            uv = np.asarray(material_uv({"emissiveTexture":ref},streams)["TEXCOORD_0"])
            faces = triangles(doc,blob,prim)
            selected = faces[np.isin(faces,ids).all(1)]
            if selected.size and neutral_emission(image,uv,selected.ravel(),strip=key in strips) is not None:
                regions[key] = (idx,side,ids,True,*flags[1:])
                if qualified is not None:
                    qualified.add(key)
                continue
        except (KeyError,ValueError):
            pass
        del regions[key]  # Intentional color or ambiguous coverage: keep source unchanged.


def rear_assignments(source,doc,blob,rows,parts,overrides,*,lamps=None):
    """Select red emitters per connected island, never recolor an entire atlas."""
    from complex_drawable import material_uv
    from glb_geometry import primitive_streams
    from PIL import Image
    from source_lamps import passive_insert, rear_channels, static_texture_strength
    active=rear_channels(doc,lamps) if lamps else {}
    sampled={}
    found={}
    coverage={}
    red_lens=False
    for idx,*_ in parts.values():
        if rows[idx]["role"]=="glass":
            r,g,b=doc["materials"][idx].get("pbrMetallicRoughness",{}).get("baseColorFactor",[1]*4)[:3]
            if r>.1 and max(g,b)<.15*r:
                red_lens=True
                break
    for key,(idx,roles,ids,x,y,z,w,h,hint) in parts.items():
        row=rows[idx]
        if (row.get("authoredEmission") or row["name"] in overrides
                or row["role"] in ("glass","paint","metallic_paint","clearcoat","rubber","interior")):
            continue
        i,j,_=map(int,key.split(":"))
        mat=doc["materials"][idx]
        pbr=mat.get("pbrMetallicRoughness",{})
        emit=mat.get("emissiveFactor",[])
        mask=mat.get("emissiveTexture")
        ref=mask or pbr.get("baseColorTexture")
        factor=emit if any(emit) else pbr.get("baseColorFactor",[1]*4)[:3]
        if not hint and not any(emit) and not ref and row["role"] not in ("light","accent"):
            continue
        if ref and (mask or not any(emit)):
            if (i,j) not in sampled:
                prim=doc["meshes"][doc["nodes"][i]["mesh"]]["primitives"][j]
                tex={"emissiveTexture":ref}
                try:
                    streams=primitive_streams(doc,blob,prim)[3]
                    uv=np.asarray(material_uv(tex,streams)["TEXCOORD_0"])
                except (KeyError,ValueError):
                    continue
                raw=mapped_texture(source,doc,blob,ref)
                with Image.open(BytesIO(raw)) as image:
                    xy=((uv%1)*image.size).astype(int)
                    if red_lens and not mask and not any(emit):
                        from native_materials import led_mask
                        with Image.open(BytesIO(led_mask(raw))) as neutral:
                            coverage[i,j]=np.asarray(neutral.getchannel("R"))[xy[:,1],xy[:,0]]
                    pixels=np.asarray(image.convert("RGB"))[xy[:,1],xy[:,0]]/255.
                    sampled[i,j]=np.where(pixels<=.04045,pixels/12.92,((pixels+.055)/1.055)**2.4)
            colors=sampled[i,j][ids]*factor
        else:
            colors=np.asarray([factor])
        r,g,b=colors.T
        red=(r>.012)&(g<r*.19)&(b<r*.16)
        center=abs(x-.5)<.065
        third=center and y>.72 and w<.45 and h<.10 and w>h
        # Narrow vertical chips are common. Apply the same coverage test as
        # front LEDs, then use the island as mask, never the entire housing.
        strip=False
        if ((i,j) in coverage and hint and not roles and y>.45 and z>.83
                and h<.14 and max(factor)==min(factor) and min(factor)>.1):
            values=coverage[i,j][ids]
            strip=led_coverage(values)
        if not strip and (red.mean()<(.16 if hint or mask else .75) or ((~red)&(colors.max(1)>.25)).mean()>.12):
            continue
        if not hint and not third and not any(emit) and (y<.38 or w<.03):
            continue
        role="brake" if third or "brake" in roles else "tail"
        # A red housing or reflector and its bulb may share a diffuse
        # atlas. A verified source switch on this side takes precedence
        # over diffuse colour alone. Keep recovered neutral LED pairs.
        if role in active and not strip:
            side="center" if abs(x-.5)<=w/2 else "left" if x<.5 else "right"
            sides=active[role]
            if side in sides or (side=="center" and {"left","right"}<=sides):
                if passive_insert(doc,(i,j),mat):
                    continue
                if role=="tail" and ref and not mask and red.all():
                    power=static_texture_strength(doc,(i,j),mat)
                    if power is not None:
                        # Keep this source image on its own UVs. A nearby bulb using
                        # the same atlas is not a switch for the surrounding artwork.
                        item=dict(role=role,color=list(factor),strength=power,mask="Base color texture",
                                  static=True,confidence="medium")
                        found[key]=((i,j),idx,ids,item)
                        continue
        # Source emission already carrying credible red color retains its tint.
        # Only inferred non-emissive assemblies require the existing red heuristic.
        color = list(emit) if any(emit) else [1.,.004,.001]
        strength = mat.get("extensions",{}).get("KHR_materials_emissive_strength",{}).get("emissiveStrength",8. if role=="brake" else 2.)
        item=dict(role=role,color=color,strength=strength,
                  mask="Source emission" if mask else "Solid",
                  confidence="high" if roles or any(emit) else "medium")
        if strip:
            item["strip"]=(x,y,w,h)
        found[key]=((i,j),idx,ids,item)
    # Require a matching opposite strip or a continuous center bar.
    strips={k:e[3].pop("strip") for k,e in found.items() if "strip" in e[3]}
    for k,(x,y,w,h) in strips.items():
        if abs(x-.5)>w/2 and not any(other!=k and found[other][1]==found[k][1]
                and abs(x+ox-1)<.025 and abs(y-oy)<.02 and abs(w-ow)<.025
                for other,(ox,oy,ow,_) in strips.items()):
            del found[k]
    return found


def resolve_auto(source,doc,blob,cfg,rows,rear=None,midline=None, vehicle_bounds=None, *, side_guard=None):
    from vehicle_lighting import detect, running_pair, neutral_clusters
    from native_materials import white_led_slots
    regions, front, led, shapes, mirrors = {}, {}, {}, {}, {}
    if vehicle_bounds is None:
        vehicle_bounds=[]
    lamps=detect(doc,blob,cfg,regions=regions,front_emitters=front,led_regions=led,rear_regions=rear,
                 midline=midline,vehicle_bounds=vehicle_bounds,strip_shapes=shapes,side_guard=side_guard,
                 mirror_regions=mirrors)
    if mirrors:
        from mirror_emitters import qualify
        qualify(source,doc,blob,cfg,rows,lamps,regions,mirrors,vehicle_bounds)
    overrides=cfg.get("material_overrides") or {}
    from rear_signals import identify
    identify(source,doc,blob,cfg,rows,lamps,regions,vehicle_bounds)
    if rear is not None:
        selected=rear_assignments(source,doc,blob,rows,rear,overrides,lamps=lamps)
        rear.clear()
        rear.update((k,v) for k,v in selected.items()
                    if not lamps.get(k,{}).get("rearIndicator"))
    white=white_led_slots(doc,rows,lamps,overrides,front)
    filter_atlas(source,doc,blob,rows,led)
    strips=running_pair(lamps,regions,led,shapes,vehicle_bounds,rows,overrides)
    qualified=set()
    filter_emissive_regions(source,doc,blob,rows,led,white,overrides,strips=strips,qualified=qualified)
    complete = neutral_clusters(regions,led,qualified)
    if not strips:
        from vehicle_lighting import secondary_running_pair
        for key in secondary_running_pair(lamps,regions,complete,shapes,vehicle_bounds,rows,overrides):
            # Leave this a review candidate until the donor also proves
            # two independent, free daytime contacts on matching housings.
            lamps[key]["secondaryRunning"]=True
    if strips and all(key in led for key in strips):
        for key in strips:
            lamps[key].update(role="daytime",confidence="medium",pairedDaytime=True)
    for key,(idx,side,_) in complete.items():
        lamp = lamps.get(key,{})
        if (lamp.get("material")!=idx or lamp.get("side")!=side or
                not (lamp.get("secondaryRunning") or lamp.get("role")=="daytime")):
            continue
        # The emission proof concerns the source UVs. Never extrapolate it
        # across a separate colour map, tint or authored glTF vertex colour.
        mat = doc["materials"][idx]
        pbr = mat.get("pbrMetallicRoughness",{})
        tint = pbr.get("baseColorFactor",[1.]*4)[:3]
        i,j,_ = map(int,key.split(":"))
        prim = doc["meshes"][doc["nodes"][i]["mesh"]]["primitives"][j]
        if (len(tint)==3 and min(tint)>0 and len(set(tint))==1
                and ("baseColorTexture" not in pbr or pbr["baseColorTexture"]==mat["emissiveTexture"])
                and "COLOR_0" not in prim.get("attributes",{})):
            lamp["neutralDaytime"] = True
    return lamps,regions,white,led

def mark_red_masks(source,doc,blob,rows,lamps,regions,overrides):
    """Measure the lit island and prove single-channel stop masks on complete triangles.

    A shared atlas can also contain white lamps or coloured graphics. Only
    the proven switch variant may interpret R as the intensity channel.
    """
    from signal_optics import profile
    from automotive import sampler_uv
    from complex_drawable import material_uv
    from glb_geometry import rows as stream
    from material_pixels import uv_coverage
    from PIL import Image

    # A geometry-only scan (including Studio's retained detection) need
    # not have a decoded image dictionary. It cannot prove a lit mask.
    if not doc.get("images") or not doc.get("textures"):
        return
    groups={}
    for key,lamp in lamps.items():
        role = "daytime" if lamp.get("secondaryRunning") else lamp["role"]
        if lamp.get("explicit") or role not in (
                "tail", "brake", "low", "high", "daytime", "indicator", "side", "reverse"):
            continue
        idx=lamp.get("material",-1)
        if not 0<=idx<len(rows):
            continue
        row=rows[idx]
        if row["role"]!="light" or row["name"] in overrides or row.get("authoredEmission"):
            continue
        material=doc["materials"][idx]
        ref=material.get("emissiveTexture")
        factors=material.get("emissiveFactor",())
        if not ref or not factors or max(factors)<=0:
            continue
        texture = ref.get("index",-1)
        if not 0<=texture<len(doc["textures"]):
            continue
        if not 0<=doc["textures"][texture].get("source",-1)<len(doc["images"]):
            continue
        base=material.get("pbrMetallicRoughness",{}).get("baseColorTexture")
        if base and sampler_uv(base)!=sampler_uv(ref):
            continue
        i,j,_=map(int,key.split(":"))
        groups.setdefault(ref["index"],{}).setdefault((i,j),[]).append(key)
    for texture,pairs in groups.items():
        raw=mapped_texture(source,doc,blob,dict(index=texture))
        digest=hashlib.sha256(raw).hexdigest()
        with Image.open(BytesIO(raw)) as image:
            rgb=np.asarray(image.convert("RGB"))
            for (i,j),keys in pairs.items():
                prim=doc["meshes"][doc["nodes"][i]["mesh"]]["primitives"][j]
                ref=doc["materials"][prim["material"]]["emissiveTexture"]
                channel="TEXCOORD_%d"%sampler_uv(ref)[0]
                if channel not in prim["attributes"]:
                    continue
                values=stream(doc,blob,prim["attributes"][channel],"VEC2",(5126,))
                uv=np.asarray(material_uv(dict(emissiveTexture=ref),{channel:values})["TEXCOORD_0"])
                if not np.isfinite(uv).all():
                    continue
                xy=np.floor((uv%1)*image.size).astype(int)
                coloured=rgb[xy[:,1],xy[:,0],1:].any(axis=1)
                faces=triangles(doc,blob,prim)
                for key in keys:
                    ids=np.asarray(regions[key],dtype=int)
                    if not ids.size:
                        continue
                    inside=np.isin(faces,ids)
                    include=inside.all(axis=1)
                    if not include.any() or (include!=inside.any(axis=1)).any():
                        continue
                    area=uv_coverage(image.size,uv,faces[include])
                    if area is None:
                        continue
                    lamp = lamps[key]
                    role = "daytime" if lamp.get("secondaryRunning") else lamp["role"]
                    measurement = profile(role, rgb[area], digest)
                    if measurement:
                        lamp["opticalMask"] = measurement
                    if role not in ("tail", "brake") or coloured[ids].any():
                        continue
                    if len(set(doc["materials"][lamp["material"]]["emissiveFactor"])) != 1:
                        continue
                    # Include bilinear neighbours, even across a repeat seam.
                    for axis in (0,1):
                        area=area|np.roll(area,1,axis)|np.roll(area,-1,axis)
                    pixels=rgb[area]
                    if not pixels[:,1:].any() and pixels[:,0].any():
                        lamps[key]["redMaskSha256"]=digest


def analyze_emitters(source, doc, binary, config, rows, *, source_doc=None, automatic=None):
    """Share island ownership, edits and projection cues with compatibility analysis."""
    manual=resolve(doc,binary,config,source_doc=source_doc)
    side_guard=None
    if automatic is None:
        rear,midline,vehicle_bounds={},[],[]
        if (not manual and config.get("import_mode")!="manual"
                and "KHR_lights_punctual" not in (doc.get("extensions") or {})
                and "KHR_lights_punctual" not in doc.get("extensionsUsed",())
                and not any(r.get("role")=="light" and (r.get("authoredEmission") or
                            r.get("name") in (config.get("material_overrides") or {})) for r in rows)):
            side_guard=dict(boxes=[])
        candidates,regions,white_leds,led_regions=resolve_auto(
            source,doc,binary,config,rows,rear,midline,vehicle_bounds,side_guard=side_guard)
    else:
        # Studio can reuse raw detection. The stages below replace regions,
        # fit lamp positions and subtract manual edits from the white set.
        lamps,detected,white,led_regions,rear,midline,vehicle_bounds=automatic
        candidates={key:dict(lamp) for key,lamp in lamps.items()}
        regions,white_leds=dict(detected),white.copy()
    # A static emissive shader on an automatic stop lamp would falsely
    # signal braking continuously. Keep its source until state binding
    # is verified. Explicit edits still take precedence.
    bindings_edits={**rear,**manual}
    edits={**{k:v for k,v in rear.items() if v[3]["role"]=="tail"},**manual}
    white_leds.difference_update(idx for _,idx,_,_ in edits.values())
    # Automatic rear masks regroup raw islands. Retain the joint evidence
    # only for intact regions of the original automatic definition.
    source_turns={(key,lamp["role"]):(frozenset(regions[key]),lamp)
                  for key,lamp in candidates.items() if lamp.get("combinedTurn") or lamp.get("rearTone")}
    manual_bindings(doc,binary,config,bindings_edits,candidates,regions,midline[0] if midline else 0.,
                    explicit=manual)
    for (key,role),(ids,original) in source_turns.items():
        current=candidates.get(key)
        if current and current["role"]==role and not current.get("explicit") and ids==frozenset(regions[key]):
            current.update((k,original[k]) for k in ("combinedTurn","rearTone","rearIndicator","confidence")
                           if k in original)
    from vehicle_lighting import prefer_source_channels, fit_emitters
    fit_emitters(doc,binary,config,candidates,regions,bounds=vehicle_bounds)
    mark_red_masks(source,doc,binary,rows,candidates,regions,config.get("material_overrides") or {})
    all_emitters=candidates
    candidates=prefer_source_channels(doc,candidates,regions,manual,config.get("material_overrides") or {})
    # A recovered trim island can share the original signal mask. Do not
    # let it move a projector or compete for a unique lamp anchor.
    from signal_pairs import recover
    paired=recover(doc,binary,config,rows,all_emitters,regions,manual,vehicle_bounds)
    if paired:
        key,lamp,ids=paired
        all_emitters={**all_emitters,key:lamp}
        regions[key]=ids
    return dict(manual=manual, rear=rear, edits=edits, lamps=candidates, regions=regions,
                all_emitters=all_emitters, bounds=vehicle_bounds, leds=led_regions, white=white_leds,
                sideGuard=side_guard)


def surface_bindings(anchors,automatic,manual):
    """Keep automatic static emitters in body space, without moving lamp anchors.

    The general emission shader loses its output on donor tail joints.
    Stock glass, stop lamps and explicit user assignments keep their bindings.
    """
    result={pair:dict(mapping) for pair,mapping in anchors.items()}
    for key,(pair,_,ids,item) in automatic.items():
        if key in manual or item["role"]!="tail":
            continue
        mapping=result.get(pair,{})
        for v in ids:
            if mapping.get(v) in ("taillight_l","taillight_r"):
                del mapping[v]
    return {pair:mapping for pair,mapping in result.items() if mapping}


def manual_bindings(doc,blob,cfg,edits,lamps,regions,midline=0.,*,explicit=None):
    """Replace edited islands in automatic candidates before rigid joint resolution."""
    if not edits:
        return
    from vehicle_scene import affine,compose
    transforms={}
    def visit(i,parent):
        node=doc["nodes"][i]
        transforms[i]=compose(parent,affine(node))
        for child in node.get("children",()):
            visit(child,transforms[i])
    for i in doc["scenes"][doc.get("scene",0)]["nodes"]:
        visit(i,affine({"rotation":cfg["orientation"]}))
    points={}
    changed={}
    for pair,idx,ids,item in edits.values():
        changed.setdefault(pair,set()).update(ids)
    for pair in changed:
        i,j=pair
        prim=doc["meshes"][doc["nodes"][i]["mesh"]]["primitives"][j]
        m=np.asarray(transforms[i])
        points[pair]=array(doc,blob,prim["attributes"]["POSITION"])@m[:3,:3].T+m[:3,3]
    from source_lamps import gta5_lighting, source_channel
    gta = gta5_lighting(doc)
    channels = {}
    for key in list(lamps):
        pair=tuple(map(int,key.split(":")[:2]))
        if pair not in changed:continue
        if gta and "sourceChannel" in lamps[key]:
            # Rear mask assignment replaces the lamp object. Keep each
            # island's checked channel even if the exporter dropped its tag.
            for vertex in regions[key]:
                channels[pair,vertex] = lamps[key]["sourceChannel"]
        regions[key]=[i for i in regions[key] if i not in changed[pair]]
        if not regions[key]:
            del lamps[key],regions[key]
    def original_channel(pair, ids):
        if not gta:
            return None
        i,j = pair
        prim = doc["meshes"][doc["nodes"][i]["mesh"]]["primitives"][j]
        return channels.get((pair,ids[0]), source_channel(prim,gta5_lighting(doc,prim)))
    # A segmented centre stop lamp can include detached end chips that
    # never cross the centreline. Join only automatic pieces on the same
    # source primitive. Some conversions permute channels 9..11. A
    # centre crossing on the named stop joint is stronger than its ID.
    import re
    from vehicle_lighting import gta5_lamp_role
    stops = set()
    for region,(pair,idx,ids,item) in edits.items():
        if not gta or item["role"]!="brake" or explicit is None or region in explicit:
            continue
        i,j=pair
        x=points[pair][ids,0]
        channel=original_channel(pair,ids)
        joint=re.sub(r"__vf_\d+$","",doc["nodes"][i].get("name","").casefold())
        centre=channel==11 or (joint=="brakelight_m" and gta5_lamp_role(channel,False)=="brake")
        if centre and x.min()<=midline<=x.max():
            stops.add(pair)
    groups={}
    for region,(pair,idx,ids,item) in edits.items():
        role=item["role"]
        if item.get("static") and explicit is not None and region not in explicit:
            continue
        if role=="ignore" or (role in ("daytime","fog","side") and item["mask"]!="Native switch"):continue
        pt=points[pair][ids]
        x=(pt[:,0].min()+pt[:,0].max())/2
        side="center" if pt[:,0].min()<=midline<=pt[:,0].max() else "left" if x<midline else "right"
        selected=explicit is None or region in explicit
        if not selected and role=="brake" and pair in stops:
            side="center"
        channel = None if selected else original_channel(pair,ids)
        group=pair,idx,role,side,selected,channel
        groups.setdefault(group,[]).extend(ids)
    for (pair,idx,role,side,selected,channel),ids in groups.items():
        pt=points[pair][ids]
        center=(pt.min(0)+pt.max(0))/2
        key="%s:%s:%s"%(*pair,min(ids))
        if key in lamps:
            # The previous cluster retained other, unedited islands.
            rest=regions.pop(key)
            other="%s:%s:%s"%(*pair,min(rest))
            lamps[other]=lamps.pop(key)
            regions[other]=rest
        lamps[key]=dict(role="indicator" if role in ("front","rear") else role,
                        yaw=180. if role in ("rear","tail","brake","reverse") else 0.,
                        side=side,material=idx,label="",
                        manual=True,explicit=selected,position=center.tolist())
        if gta and not selected:
            lamps[key]["sourceChannel"] = channel
        regions[key]=ids
