import reference_data
"""Import checks. Rules receive an analysis, never mutate an asset or the donor."""
from collections import Counter
from inspect import signature
import logging
import re
import numpy as np
from project import effective_fit, LOCAL, load, plan, preflight
from fit_scene import inspect_scene
from viewport import array

RULES = {}
CHECKS = []


def rule(key, category, condition, strategy, dependencies, structures, procedure):
    def register(check):
        # The dispatcher always supplies exactly one Analysis. Helpers that
        # require a completed plan must run inside the owning rule.
        signature(check).bind(object())
        RULES[key] = dict(category=category, detection=condition, correction=strategy,
                          dependencies=dependencies, structures=structures, validation=procedure,
                          confidence="High for measured facts, medium for geometric estimates, low for name hints",
                          native="Unverified on this source", regression="test_import_rules.ImportRules.test_"+check.__name__)
        CHECKS.append((key,check))
        return check
    return register


def apply_verified(p, doc, blob):
    """Fill unset template settings on a fresh import only. Never commit guessed seats."""
    cfg, fit = p["config"], p["fit"]
    if p["template"] != "phoenix" or cfg.get("wheel_source") != "native":
        return []
    from startup_family import ATTACHMENTS
    changes = []
    if "omit_visuals" not in fit:
        fit["omit_visuals"]=list(ATTACHMENTS)
        changes.append("omit_visuals")
    if "seat_preview" not in cfg and not cfg.get("apply_seat_anchors"):
        seats=inspect_scene(doc,blob,cfg)["seats"]
        if seats:
            cfg["seat_preview"]=seats
            changes.append("Seat guides only")
    return changes


def dimensions(scene, mounts=None):
    wheels=scene["wheels"]
    out={"source_extent":(np.array(scene["bounds"][1])-scene["bounds"][0]).tolist()}
    if set(wheels) != {"lf","rf","lr","rr"}:return out
    def spans(points):
        return [sum(points[k][2] for k in ("lr","rr"))/2-sum(points[k][2] for k in ("lf","rf"))/2,
                points["rf"][0]-points["lf"][0],points["rr"][0]-points["lr"][0]]
    raw=spans({k:w["center"] for k,w in wheels.items()})
    out["axles"]=raw
    if mounts is None:return out
    target=spans(mounts)
    if not np.isfinite(raw+target).all() or min(raw)<=0 or min(target)<=0:return out
    scales=np.array(target)/raw
    if not np.isfinite(scales).all():return out
    factor=float(np.median(scales))
    out.update(axles=raw, target=target, estimated_scale=factor,
               score=round(100*min(scales)/max(scales)),scale_spread=float(max(scales)/min(scales)),
               estimated_dimensions=(factor*np.array(out["source_extent"])).tolist())
    return out


def hub_positions(ref):
    mounts = ref["wheel_mounts"]
    if len(mounts) != 4 or {m["bone"] for m in mounts} != {"wheel_lf","wheel_rf","wheel_lr","wheel_rr"}:
        raise ValueError("Four distinct native wheel mounts required.")
    return {m["bone"][6:]:(x,z,-y) for m in mounts for x,y,z in [m["centre"]]}


class Analysis:
    def __init__(self,p,doc,blob):
        self.p,self.doc,self.blob=p,doc,blob
        self.rows=[]
        self.data={}
        self.scene=inspect_scene(doc,blob,p["config"])

    def issue(self,level,component,cause,action,confidence="High",target=None,page=1):
        self.rows.append(dict(rule=self.key,severity=level,component=component,cause=cause,
                              action=action,confidence=confidence,target=target,page=page,
                              native=RULES[self.key]["native"]))


@rule("fit.axes","Fit","Measure wheelbase and tracks against mount pivots","Review fit before changing anchors",
      "Native wheel mounts","Individual or merged tires","Inspect wheels under steering and suspension travel")
def fit(a):
    # Report measured source hubs even when local donor resources are unavailable.
    a.data["fit"]=dimensions(a.scene)
    method=a.scene.get("method")
    if a.scene.get("ground_planes"):
        a.issue("Info","Ground plane","Transparent ground quad excluded from vehicle dimensions","Check fitted preview against original.")
    if method:
        estimated=any(w.get("anchor_only") and not w.get("source_joint") for w in a.scene["wheels"].values())
        a.issue("Warning" if estimated else "Info","Compatibility fallback applied" if estimated else "Automatically configured",
                "Hub detection: "+method,"Check clearance and overlapping wheels in fitted preview." if estimated else "Verify wheel centers.","Low" if estimated else "High",page=5)
    if a.scene["seats"] and any("Estimated" in s.get("confidence","") for s in a.scene["seats"].values()):
        a.issue("Warning","Manual refinement recommended","Seat guides estimated from cabin bounds. Native seating retained.","Review occupant height before enabling offsets.","Low",page=4)
    a.data["wheels"]=a.scene["wheels"]
    a.data["orientation"]=a.p["config"]["orientation"]
    a.data["separate_wheel_roots"]=len({v["node"] for v in a.scene["wheels"].values()})
    if a.data["separate_wheel_roots"]==1 and len(a.scene["wheels"])==4:
        a.issue("Info","Shared tire mesh","Four local anchors on one mesh","Check the reconstructed positions and source compatibility in Wheels.","Medium",page=5)
    if a.p["config"].get("wheel_meshes"):
        a.issue("Info","Native wheels",f"{len(a.p['config']['wheel_meshes'])} additional wheel-only mesh candidates","Check fitted preview against source.","Medium",page=5)
    a.data["profile"]=dict(template=a.p["template"],stock_physics=True,alternatives=[],
                           omitted=a.p["fit"].get("omit_visuals",[]),brakes=effective_fit(a.p).get("brake_scale"))
    for k,w in a.scene["wheels"].items():
        gap=(w["center"][1]-w["radius"]-a.scene["bounds"][0][1])/w["radius"]
        if abs(gap)>.15:
            a.issue("Warning",k,"Tire bottom differs from source floor by over 15% of radius","Check ground contact and suspension travel.","Medium",("anchor",k),5)
    from donor_profiles import require
    a.selected_path, ref=reference_data.reference(require(a.p["template"])+".zft")
    a.selected_reference = ref
    mounts=hub_positions(ref)
    d=dimensions(a.scene,mounts)
    a.data["fit"]=d
    cfg=a.p["config"]
    if "score" in d and set(cfg.get("wheels",{}))=={"lf","rf","lr","rr"}:
        # Match the compiler's uniform or track-based placement for headroom.
        from complex_drawable import scene_instances
        placement=scene_instances(a.doc,cfg,ref,placement_only=True)
        scale=np.diag(placement)[:3]
        d.update(estimated_scale=float(scale[1]),
                 estimated_dimensions=(scale*d["source_extent"]).tolist())
    if "score" not in d:
        a.issue("Warning","Wheel geometry","Four measurable hubs unavailable","Review manual anchors and orientation","Medium",page=5)
        return
    a.issue("Info",a.p["template"].title()+" · donor profile",
            f"Axle proportion fit {d['score']}/100 · wheelbase and tracks "+", ".join(f"{n:.4g}" for n in d["axles"]),
            f"Estimated scale ×{d['estimated_scale']:.4g}. Check fitted collision and native suspension clearance.","Medium",page=5)
    if d["scale_spread"]>1.12:
        a.issue("Warning","Proportions","Wheelbase and track scales differ by over 12%","Check body stretching in fitted preview","Medium",page=5)
    if a.scene["backwards"]:
        a.issue("Warning","Direction","Component cues suggest reversed travel","Review forward axis under Geometry and orientation before fitting","Low",page=1)
    for k,w in a.scene["wheels"].items():
        if "anchor" in w and np.linalg.norm(np.array(w["anchor"])-w["center"])>.15*w["radius"]:
            a.issue("Warning",k,"Anchor offset exceeds 15% of tire radius","Inspect wheel pivot","Medium",("anchor",k),5)


@rule("fit.clearance","Fit","Compare fitted geometry with the inherited collision envelope",
      "Report gaps without changing the donor","Prepared intact composite","Four assigned anchors",
      "Check obstacles, ground, curbs and entry in game")
def clearance(a):
    from collision_fit import describe, offsets, read_envelope
    from complex_drawable import scene_instances
    from donor_profiles import pinned_reference
    from reference_fragment import ReferenceFragment
    from vehicle_scene import point
    if not getattr(a, "selected_path", None):
        return
    pinned_reference(a.p["template"], "", a.selected_reference)
    count, collision, original = read_envelope(ReferenceFragment(a.selected_path))
    row = a.data["clearance"] = dict(children=count, inherited=collision.tolist(),
                                     stockOffsets=offsets(collision, original))
    cfg = a.p["config"]
    if set(cfg.get("wheels",{})) != {"lf","rf","lr","rr"}:
        return
    matrix = scene_instances(a.doc, cfg, a.selected_reference, placement_only=True)
    corners = np.array([(x,-z,y) for x,y,z in (point(matrix, p) for p in a.scene["bounds"])])
    # The placement returned above is a positive, axis-aligned scale and translation.
    fitted = np.array([corners.min(axis=0), corners.max(axis=0)])
    if not np.isfinite(fitted).all():
        raise ValueError("Check fitted body bounds and wheel anchors.")
    delta = row["estimatedOffsets"] = offsets(collision, fitted)
    excess = [face for face in delta if abs(delta[face]) > abs(row["stockOffsets"][face])+1e-5]
    a.issue("Info","Inherited collision · estimated",describe(delta) +
            (" Larger gaps than the stock vehicle at " + ", ".join(excess) + "." if excess else ""),
            "Check curb, obstacle and entry clearance in game. Source bounds include wheel geometry. "
            "These boxes do not predict exact contact.","Medium",page=14)


def profile_geometry(a, donor):
    """Compare prepared references only. The normal donor gate still owns eligibility."""
    from donor_profiles import TIERS, pinned_reference
    from occupant_fit import PAIRS
    from panels import JOINTS
    hierarchy = mounts = None
    for tier in TIERS:
        selected = not tier and donor == a.p["template"]
        ref = getattr(a, "selected_reference", None) if selected else None
        if ref is None:
            _, ref = reference_data.reference(donor+tier+".zft")
        pinned_reference(donor, tier, ref)
        joints = [(b["name"],b["parent"]) for b in ref["drawable"]["skeleton"]]
        hubs = hub_positions(ref)
        if hierarchy is not None and (joints != hierarchy or hubs != mounts):
            raise ValueError("Joint hierarchy or wheel mounts differ between detail levels.")
        hierarchy, mounts = joints, hubs
    bones = {name for name, _ in hierarchy}
    if len(bones) != len(hierarchy):
        raise ValueError("Ambiguous joint names in the prepared profile.")
    cfg = a.p["config"]
    required = {"chassis", *("wheel_"+key for key in mounts)}
    required.update(JOINTS[role] for role in cfg.get("panels",{}))
    if cfg.get("apply_seat_anchors",True):
        for side in cfg.get("seat_preview",{}):
            required.update(PAIRS[side])
    if "steering_target" in cfg:
        required.add("steeringwheel")
    if required - bones:
        raise ValueError("Missing selected joints: "+", ".join(sorted(required-bones)))
    d = dimensions(a.scene, mounts)
    if "score" not in d:
        raise ValueError("Check front/rear and left/right wheel anchors.")
    return dict(axles=d["target"], score=d["score"], scaleSpread=d["scale_spread"],
                jointCount=len(bones), steering="steeringwheel" in bones,
                frontSeats=sorted(side for side,names in PAIRS.items() if set(names) <= bones),
                panels=sorted(role for role,joint in JOINTS.items() if joint in bones))


@rule("fit.profiles","Fit","Compare prepared, pinned tiers and selected joints","Retain the selected donor",
      "Prepared donor references","Four measured wheel centres","Verify each candidate independently in game")
def donor_comparison(a):
    from donor_profiles import PINS
    profile = a.data.get("profile")
    if profile is None or "axles" not in a.data.get("fit",{}):
        return
    from donor_matching import reviewed
    choice=reviewed(a.p) or {}
    if isinstance(choice,dict) and choice.get("id")==a.p["template"] and "results" in choice:
        from donor_profiles import requested_wheels
        current=requested_wheels(a.p["config"])==choice.get("wheelMode")
        profile["alternatives"]=[r["id"] for r in choice.get("alternatives",[])]
        profile["lastFit"]=choice["results"]
        a.issue("Info","Last measured donor fit",choice["summary"] if current else "Wheel source changed.",
                "Compare donors to measure the current setup, review findings and inspect contact shapes.",
                "Medium",page=6)
        return
    matches, skipped = [], []
    for name in sorted(PINS):
        try:
            matches.append(dict(donor=name, **profile_geometry(a,name)))
        except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
            skipped.append(dict(donor=name, reason=str(exc) or "Incomplete local reference."))
    matches.sort(key=lambda row:(row["scaleSpread"],row["donor"]))
    profile.update(geometryComparison=matches, unavailable=skipped)
    profile["alternatives"] = [r["donor"] for r in matches if r["donor"] != a.p["template"]]
    if len(matches) > 1:
        scores = ", ".join(f"{r['donor']} {r['score']}/100" for r in matches)
        tied = matches[0]["score"] == matches[1]["score"]
        a.issue("Info","Axle proportions",scores,
                ("No clear geometric preference. " if tied else "") +
                "Only axle spacing and selected joint availability were compared. "
                "Check panel fit and handling before changing the donor. Current selection retained.",
                "Medium",page=6)
    for row in skipped:
        if row["donor"] != a.p["template"] or "score" in a.data["fit"]:
            a.issue("Info",row["donor"]+" · comparison unavailable",row["reason"],
                    "Prepare the profile to compare its geometry. The selected donor is unchanged.",page=6)


@rule("scene.parts","Components","Token and transformed geometry search","Preview seats, preserve manual placements",
      "Scene hierarchy","Static scene","Inspect occupant, entry, roof, camera and donor clearance")
def parts(a):
    labels={}
    nodes=a.doc["nodes"]
    for i,n in enumerate(nodes):
        text=n.get("name","").lower()
        for token in ("seat","steering","pedal","door","hood","bonnet","trunk","interior","wheel","rim",
                      "tire","glass","headlight","taillight","collision","brake","mirror","bumper"):
            if token in text:labels.setdefault(token,[]).append(i)
    a.data.update(components=labels,nodes=len(nodes),skins=len(a.doc.get("skins",[])),
                  transformed=sum(any(k in n for k in ("matrix","rotation","scale","translation")) for n in nodes),
                  seat_candidates=a.scene["seats"], identity=a.p.get("identityOrigins",{}))
    a.issue("Info","Components",", ".join(f"{k} {len(v)}" for k,v in labels.items()) or "No named groups",
            "Name hints only. Check resource hierarchy.","Low",page=3)
    a.issue("Info" if a.scene["seats"] else "Warning","Occupants",f"{len(a.scene['seats'])} seat guides. Camera and exit paths unverified.",
            "Review guides in Interior before enabling offsets.","Low",page=4)
    if a.p["config"].get("seat_preview"):
        factor=a.data.get("fit",{}).get("estimated_scale")
        for side,seat in a.p["config"]["seat_preview"].items():
            if factor and (a.scene["bounds"][1][1]-seat["position"][1])*factor<.82:
                a.issue("Warning",side,"Low estimated clearance above seat","Check headroom against the roof in the occupant editor.","Low",("anchor",side),4)
    if a.p["template"]=="phoenix" and not a.p["fit"].get("omit_visuals"):
        a.issue("Warning","Donor","Optional donor parts retained","Review optional parts under Donor or use Auto Configure.",page=6)
    if any("skin" in n for n in nodes):
        a.issue("Error","Skin","Source skin deformation is not transferred","Review rest pose and skeleton.",page=6)


@rule("mesh.integrity","Geometry","Inspect indices, area, transforms, UVs and vertex frames",
      "Skip non-surfaces, preserve source, rebuild supported frames","glTF buffers","Triangle lists",
      "Compare silhouette, seams and fitted LODs")
def geometry(a):
    doc,blob=a.doc,a.blob
    stats=Counter(meshes=len(doc["meshes"]), skipped=doc.get("_skipped_guides",0))
    stats["mirrored"]=sum(bool(np.linalg.det(m[:3,:3])<0) for m in a.scene["matrices"].values())
    if stats["skipped"]:
        a.issue("Info","Non-surfaces",f"Skipped {stats['skipped']} line/point primitives","Source preserved.")
    seen=set()
    for i,m in enumerate(doc["meshes"]):
        for p in m["primitives"]:
            attrs=p["attributes"]
            v=array(doc,blob,attrs["POSITION"])
            ix=array(doc,blob,p["indices"]).reshape(-1) if "indices" in p else np.arange(len(v))
            target=("mesh",i)
            name=m.get("name") or f"Mesh {i}"
            if p.get("mode",4)!=4 or len(ix)%3 or np.any(ix>=len(v)) or not np.isfinite(v).all():
                a.issue("Blocking",name,"Invalid triangle stream","Re-export indexed triangles.",target=target)
                continue
            signature=(attrs["POSITION"],p.get("indices"),p.get("material"),i)
            if signature in seen:
                a.issue("Warning",name,"Repeated surface and material references","Check for intentional layering or depth flicker.","Medium",target)
            seen.add(signature)
            faces=ix.reshape(-1,3)
            x,y,z=v[faces].transpose(1,0,2).astype(float)
            cross=np.cross(y-x,z-x)
            bad=int(np.count_nonzero(~cross.any(axis=1)))
            stats.update(triangles=len(faces),vertices=len(v),degenerate=bad,primitives=1,
                         missing_normals=int("NORMAL" not in attrs),missing_tangents=int("TANGENT" not in attrs),
                         partitioned=int(len(ix)>65535))
            for uv in (k for k in attrs if k.startswith("TEXCOORD_")):stats[uv]+=1
            if bad:
                a.issue("Warning",name,f"{bad} zero-area triangles","Review mesh cleanup in source.",target=target)
            if "NORMAL" in attrs:
                n=array(doc,blob,attrs["NORMAL"])
                if not np.isfinite(n).all() or np.any(np.linalg.norm(n,axis=1)<1e-8):
                    a.issue("Error",name,"Invalid surface normals","Recalculate source normals.",target=target)
                elif len(faces) and np.mean(np.sum(cross*n[faces[:,0]],axis=1)<0)>.8:
                    a.issue("Warning",name,"Most normals oppose winding","Inspect sidedness before flipping.","Medium",target)
            if "material" not in p or p["material"]>=len(doc.get("materials",[])):
                a.issue("Blocking",name,"Missing material binding","Assign a glTF material.",target=target)
            else:
                mat=doc["materials"][p["material"]]
                for group in (mat,mat.get("pbrMetallicRoughness",{})):
                    for key,r in group.items():
                        if key.endswith("Texture") and isinstance(r,dict):
                            uv=r.get("extensions",{}).get("KHR_texture_transform",{}).get("texCoord",r.get("texCoord",0))
                            if f"TEXCOORD_{uv}" not in attrs:
                                a.issue("Error",name,f"{key} references missing UV{uv}","Repair texture coordinates.",target=target)
    if stats["missing_tangents"] or stats["missing_normals"]:
        a.issue("Info","Surface frames",f"{stats['missing_normals']} primitives without normals and {stats['missing_tangents']} without tangents",
                "Compiler builds missing frames. Inspect normal maps under moving light.")
    if stats["mirrored"]:
        a.issue("Info","Mirrored nodes","Negative transform determinant","Compiler reverses winding on mirrored instances.")
    a.data["geometry"]=dict(stats)
    a.issue("Info","Geometry",f"{stats['triangles']:,} source triangles · {stats['mirrored']} mirrored transforms",
            f"{stats['partitioned']} large primitives. Inspect high, medium and base previews.",page=8)


def texture_findings(a):
    """Report each missing source once and keep every affected slot in local diagnostics."""
    from gta5_surface import texture_usage, replacement_inputs
    uses,constants,decoded=texture_usage(a.doc)
    a.data["missingTextureUses"]=uses
    reduced = replacement_inputs(a.doc, uses)
    a.data["substituteInputs"] = reduced
    a.data["constantDiffuseMaterials"]=sorted(constants)
    if constants:
        a.issue("Info","Diffuse colours",f"{len(constants)} materials use explicit source colour constants.",
                "The dictionary reference remains in the detailed report. No brightness adjustment applied.",page=2)
    for name,slots in sorted(uses.items()):
        indices=sorted({i for group in slots.values() for i in group})
        detail=f" · {len(indices)} material{'s' if len(indices)!=1 else ''}" if indices else ""
        if name in decoded:
            a.issue("Info","Texture dictionary",f"{name} · used the encoded colour",
                    "An embedded image takes priority on reimport.",page=2)
            continue
        if name in reduced:
            detail = " · ".join(sorted({entry["input"] for entry in reduced[name]}))
            a.issue("Info","Material fallback",f"{name} unavailable · {detail}",
                    "For the original detail, include the matching shared YTD beside the archive and refresh as a copy.",
                    target=("material",indices[0]),page=2)
            continue
        a.issue("Warning","Texture dictionary","Missing map "+name+detail,
                "Restore the matching source texture dictionaries and reimport. Runtime displays may have no static image.",
                target=("material",indices[0]) if indices else None,page=2)
    return constants


@rule("material.pbr","Materials","Inspect source PBR and compiler classifications","Keep source factors and overrides",
      "Material plan","glTF PBR","Compare in daylight, shadow and motion")
def materials(a):
    rows=plan(a.doc,a.p["config"]["material_overrides"])
    from vehicle_lighting import legacy_gta5_lighting
    if legacy_gta5_lighting(a.doc):
        a.issue("Warning","Lighting", "GTA V source light IDs are missing", "Reimport the original mod to recover source colors and lamp functions.",page=11)
    if any(row["role"]=="light" or "baseColorTexture" in row["textures"] for row in rows):
        from light_assignments import analyze_emitters
        from lamp_preview import surface_plan
        from pathlib import Path
        cfg=a.p["config"]
        data=analyze_emitters(Path(a.p["source"]),a.doc,a.blob,cfg,rows,
                              source_doc=getattr(a,"source_doc",None))
        lamps=data["lamps"]
        appearance,slots=surface_plan(a.doc,cfg,rows,data)
        a.lights=data,appearance,slots
        review={}
        covers=[]
        for key,lamp in lamps.items():
            if lamp["role"]!="review":
                continue
            i=lamp["material"]
            if i>=0 and rows[i]["role"]=="glass":
                covers.append(key)
                continue
            if key in data["edits"] and data["edits"][key][3]["role"] in ("tail","ignore"):
                continue
            review.setdefault((key.rsplit(":",1)[0],i,lamp["label"]),[]).append(key)
        a.data["lightReview"]=[keys for keys in review.values()]
        a.data["lampCovers"]=covers
        for (pair,i,label),keys in review.items():
            a.issue("Warning","Lighting",f"{pair} · {len(keys)} unresolved region(s) on {label}",
                    "Inspect the highlighted area. Assign a light only if this surface emits light.",
                    "Low",("material",i),11)
            a.rows[-1]["surface"] = pair
        if covers:
            a.issue("Info","Lighting",f"{len(covers)} transparent cover regions separated from emitters.",
                    "Inspect the lights behind the covers in Lighting.",page=11)
        if data["leds"] or data["white"]:
            a.issue("Info","Lighting",f"Automatic front LED analysis · {len(data['leds'])} regions, {len(data['white'])} neutral material candidates.",
                    "Only neutral highlights qualify for colour correction. Check the preview.",page=11)
    images=a.doc.get("images",[])
    a.data["source_pbr"]=[{k:m[k] for k in ("name","pbrMetallicRoughness","doubleSided","alphaMode","alphaCutoff","emissiveFactor","extensions","normalTexture","emissiveTexture","occlusionTexture") if k in m} for m in a.doc["materials"]]
    a.data.update(images=len(images),external_images=sum("uri" in i and not i["uri"].startswith("data:") for i in images),
                  materials=rows)
    a.issue("Info","Materials",f"{len(rows)} materials · {len(images)} images","Inspect shader assignments.",page=2)
    for i,t in enumerate(a.doc.get("textures",[])):
        if not 0<=t.get("source",-1)<len(images):
            a.issue("Blocking",f"Texture {i}","Missing standard image source","Export a PNG or JPEG fallback.",page=2)
    # A missing name is a hint, never a reason to synthesize or delete a surface.
    plates=re.compile(r"(?:^|[^a-z])(?:(?:license|licence|number|reg|vehicle)[ _.-]*)?plate(?:s|[0-9]+)?(?:$|[^a-z])",re.I)
    plate_ids=set()
    for node in a.doc.get("nodes",[]):
        mesh_id=node.get("mesh")
        if mesh_id is None:
            continue
        mesh=a.doc["meshes"][mesh_id]
        owner=any(plates.search(o.get("name","")) for o in (node,mesh))
        for primitive in mesh.get("primitives",[]):
            i=primitive.get("material")
            if i is not None and 0<=i<len(rows) and (owner or plates.search(rows[i]["name"])):
                plate_ids.add(i)
    a.data["plateMaterials"]=sorted(plate_ids)
    if not plate_ids:
        a.issue("Warning","Number plates","No separate number plate identified by name.",
                "Check both bumpers and shared textures. Plate graphics may be baked into the body.","Low",page=2)
    constants=texture_findings(a)
    from gta5_paint import paint_variations
    palette=paint_variations(a.doc) if a.doc.get("asset",{}).get("generator")=="Vehicle Forge" else {}
    for i,(r,m) in enumerate(zip(rows,a.doc["materials"])):
        from complex_drawable import compatible_samplers
        _,fallback=compatible_samplers(m,r)
        notes=list(r["notes"])+fallback
        spec=m.get("_gtaSurface",{}).get("missingSpecular")
        if spec:
            notes=[note for note in notes if note!="Missing source specular texture "+spec]
        pbr=m.get("pbrMetallicRoughness",{})
        for group in (m,pbr):
            for key,ref in group.items():
                if key.endswith("Texture") and isinstance(ref,dict) and not 0<=ref.get("index",-1)<len(a.doc.get("textures",[])):
                    a.issue("Blocking",r["name"],"Invalid "+key+" index","Reconnect source image.",target=("material",i),page=2)
        mode=m.get("alphaMode","OPAQUE")
        base=pbr.get("baseColorFactor",[1]*4)
        if len(base)==4 and (mode=="BLEND" and base[3]<=0 or mode=="MASK" and base[3]<m.get("alphaCutoff",.5)):
            a.issue("Warning","Number plate" if i in plate_ids else r["name"],
                    "Source alpha hides this surface, even with an opaque texture.",
                    "Check transparency and layer visibility. Keep intentional hidden surfaces.",
                    target=("material",i),page=2)
        if i not in constants and max(base[:3])<.003:
            paint=r.get("sourcePaint")
            channel=paint.get("channel") if isinstance(paint,dict) else None
            if type(channel) is int and any(base[:3]==row.get(str(channel)) for row in palette.values()):
                a.data.setdefault("darkSourcePaint",[]).append(i)
            else:
                notes.append("near-black base factor")
        if m.get("alphaMode","OPAQUE") not in ("OPAQUE","BLEND","MASK"):notes.append("unknown alpha mode")
        if pbr.get("metallicFactor",1)>.9 and pbr.get("roughnessFactor",1)<.05:notes.append("mirror-like finish")
        # Keep approximations in the report without conflating them with
        # damaged assets. Unknown and mixed warnings still require review.
        from surface_response import NATIVE_APPROXIMATIONS
        if notes and set(notes) <= NATIVE_APPROXIMATIONS:
            a.issue("Info","Native material limits"," · ".join(notes),
                    "Compare the compiled finish with the preview. The source remains editable.",
                    "High",("material",i),2)
        elif notes:
            a.issue("Warning",r["name"]," · ".join(notes),"Review material and reflections.","Medium",("material",i),2)



def readiness(rows):
    """Report blockers and recommendations without claiming native validation."""
    counts=Counter(i["severity"] for i in rows)
    blocked=counts["Blocking"]+counts["Error"]
    if blocked:
        return "blocked",f"Action required ({blocked})", "#ff748b"
    if counts["Warning"]:
        return "review",f"Review recommended ({counts['Warning']})", "#f3c06b"
    return "ready","Ready to compile", "#7edbcf"


def verified_beams(records, positions):
    """Only an imported, matched low beam can supply the missing high-beam origin."""
    matched=[]
    for name,_,link,source in records.values():
        if source!="Shared low beam" or link not in records:
            continue
        low,_,_,origin=records[link]
        if (origin in ("Imported joint","Detected geometry") and low.startswith("headlight_")
                and name=="headlight_hi_"+low.removeprefix("headlight_")
                and name in positions and low in positions
                and np.array_equal(positions[low],positions[name])):
            matched.append(name)
    return sorted(matched)


def beam_layout(a,ref,data,selected,switches):
    """Check the final projected positions, including any manual displacement."""
    from complex_drawable import scene_instances
    from emitter_layout import layout,compile_layout
    cfg=a.p["config"]
    for pair,_,ids,item in data["edits"].values():
        if item["role"]=="ignore":
            for vertex in ids:
                selected.get(pair,{}).pop(vertex,None)
    placement=np.asarray(scene_instances(a.doc,cfg,ref,placement_only=True))
    records=layout(a.doc,cfg,data["lamps"],data["regions"],selected,ref["drawable"]["skeleton"],
                   placement,data["bounds"],emitters=data["all_emitters"],switches=switches)
    positions,_,_=compile_layout(records,cfg,placement,data["lamps"])
    from vehicle_lighting import single_optics
    a.data["sharedHighBeams"]=verified_beams(records,positions)
    a.data["singleHeadlightOptics"]=single_optics(data["lamps"],switches,records)


def check_rear_switches(a, lamps, switches):
    """A combined source candidate can still fail on the selected rig."""
    from lamp_preview import combined_turn, switched_rear_side
    expected = {combined_turn(lamp) for lamp in lamps.values()} - {""}
    if not expected or switches is None:
        return
    available = {switched_rear_side(item) for item in switches.values()}
    for side in sorted(expected-available):
        a.issue("Warning", "Lighting", f"No confirmed {side} rear indicator on the selected vehicle.",
                "The source shares its brake light. Check the rear light contacts or compare donors.",
                "Medium", page=11)


@rule("motion.bindings","Components","Run the native fit planners before writing resources",
      "Review unmatched joints and component ownership in the fitted model","Prepared native reference",
      "Component parents, collision guides and deformation cells","Exercise controls, travel, doors and glass in game")
def bindings(a):
    if not getattr(a,"selected_path",None) or not a.data.get("materials"):
        return
    from reference_fragment import ReferenceFragment
    from deformation_lattice import DamageMap
    import articulation, occupant_pipeline
    config=a.p["config"]
    donor=a.p["template"]
    ref=a.selected_reference
    if config.get("wheels") and config.get("wheel_source","imported")=="imported":
        import wheel_fit
        try:
            checked=wheel_fit.resolve(a.doc,a.blob,config,donor,ref)
        except (ValueError,OSError) as exc:
            a.issue("Blocking","Wheel assembly",str(exc),"Review the four roots and brakes or choose donor wheels.",page=5)
        else:
            a.data["importedComponents"]=sorted(checked.components)
            a.issue("Info","Wheel assembly","Imported "+", ".join(sorted(checked.components)),
                    "Other compatible wheel parts stay native. Check clearance at full steering lock.",page=5)
    try:
        cabin=occupant_pipeline.prepare(a.doc,a.blob,config,ref,a.p.get("model"))
    except ValueError as exc:
        a.issue("Blocking","Cabin",str(exc),"Check seat, driver side and steering overrides.",page=4)
    else:
        info=cabin["diagnostics"]
        a.data["cabin"]=dict(seats=sorted(cabin["offsets"]),steering=bool(cabin["primitives"]),
                             grip=info.get("steeringGrip"))
        for note in info["warnings"]:
            a.issue("Warning","Cabin",note,"Check headroom, pedal reach and the steering plane.",page=4)
    try:
        damage=DamageMap.from_stock(donor)
        rig=articulation.plan(a.doc,a.blob,config,ref,ReferenceFragment(a.selected_path),
                              a.data["materials"],damage)
    except ValueError as exc:
        a.issue("Blocking","Moving parts",str(exc),"Review component roots, hinges and collision guides.",page=3)
        return
    if rig is None:
        a.issue("Warning","Moving parts","The selected settings retain the legacy panel setup.",
                "Check donor glass, damage and openings against the model.",page=3)
        return
    if getattr(a,"lights",None):
        from lamp_preview import switch_plan
        from vehicle_lighting import bindings as select
        data,appearance,slots=a.lights
        selected=select(data["lamps"],a.data["materials"],ref["drawable"]["skeleton"],data["regions"])
        sections={}
        switches=switch_plan(a.doc,config,donor,ref,data,selected,appearance,slots,rig,damage,
                             sections=sections)
        a.data["lampSwitches"]=switches
        check_rear_switches(a,data["lamps"],switches)
        beam_layout(a,ref,data,selected,switches)
        for key,decision in switches.items():
            if decision["mode"]=="unlit":
                # A continuous source can span a fixed wing and a moving lid.
                # The generated section key need not exist in the source scan.
                lamp,_=sections[key]
                name=decision.get("requested") or decision["role"]
                a.issue("Warning","Lighting",f"{name} ({key}) has no compatible switch on its moving part.",
                        "The lens stays on its panel. Check the panel assignment and compare donors.",
                        target=("material",lamp["material"]),page=11)
    a.data["movingParts"]=rig.details
    for note in rig.warnings:
        a.issue("Warning","Moving parts",note,
                "Review components, window centres and damage regions.",page=3)
    panes=[k for k in rig.details if k.startswith(("window_", "windscreen"))]
    if not panes and any(m["role"]=="glass" for m in a.data["materials"]):
        a.issue("Warning","Glass","No moving window assignment confirmed.",
                "Review the pane roots. A glass material alone does not establish breakage.","Medium",page=13)
    count=sum(1 for part in rig.details.values() if part.get("primitives"))
    a.issue("Info","Native parts",f"{count} groups fitted, including {len(panes)} window groups",
            "Check movement, collision and deformation in game.",page=3)


def _failure(a, exc, *, page=None):
    """Distinguish rejected input from a broken check. Both block the build."""
    from concurrent.futures import CancelledError
    if isinstance(exc, (CancelledError, MemoryError)):
        raise exc
    if isinstance(exc, (ValueError, OSError, np.linalg.LinAlgError)):
        if page is None:
            page = {"fit.axes": 5, "fit.clearance": 14, "fit.profiles": 6,
                    "scene.parts": 3, "material.pbr": 2, "motion.bindings": 3}.get(a.key, 1)
        if isinstance(exc, OSError) or "reference" in str(exc).casefold():
            page = 9
        a.issue("Blocking", RULES[a.key]["category"], str(exc) or type(exc).__name__,
                "Check the reported file and local setup." if page == 9 else
                "Review the reported values in the linked editor.", page=page)
        return
    import traceback
    from project import HOME, workspace_paths
    logging.getLogger(__name__).exception("Studio validation failed in %s", a.key)
    try:
        with (workspace_paths.root(HOME)/"error.log").open("a", encoding="utf8") as log:
            print("Validation", a.key, file=log)
            traceback.print_exception(exc, file=log)
    except (OSError, ValueError):
        pass  # The console still receives the traceback if storage is offline.
    a.issue("Blocking", "Studio error", f"An internal check failed ({a.key}).",
            "Save your project and report this check with the local error log. No source edits are required.",
            page=None)
    a.rows[-1]["internal"] = True


def analyze(p,doc,blob,*,source_doc=None):
    a=Analysis(p,doc,blob)
    a.source_doc=source_doc
    for a.key,check in CHECKS:
        try:check(a)
        except Exception as exc:
            _failure(a, exc)
    if getattr(a,"lights",None) and "materials" in a.data:
        from vehicle_lighting import diagnostics as lamp_diagnostics
        a.key="material.pbr"
        data=a.lights[0]
        shared=a.data.get("sharedHighBeams",[])
        single=a.data.get("singleHeadlightOptics",{})
        if single:
            a.issue("Info","Lighting","One headlight pair. No independent high-beam sockets on this rig.",
                    "High beam uses the same lenses in preview. Check native switching in game.",page=11)
        if shared:
            a.issue("Info","Lighting",", ".join(shared)+" share the imported low beam positions.",
                    "Check high beam switching in game.",page=11)
        try:
            notes=lamp_diagnostics(data["lamps"],rows=a.data["materials"],regions=data["regions"],shared_beams=shared+list(single.values()))
        except Exception as exc:
            _failure(a, exc, page=11)
        else:
            for note in notes[1:-1]:
                if not note.startswith("Daytime switching"):
                    a.issue("Warning","Lighting",note,"Check matching functions and source positions in Lighting.","Medium",page=11)
    a.key="fit.axes"
    try:
        _,_,messages=preflight(p,source_only=True)
        if messages:a.issue("Info","Automatic recovery"," · ".join(messages),"Apply Auto Repair All to update the project.",page=5)
    except (ValueError,OSError) as exc:
        a.issue("Blocking","Project",str(exc),"Resolve before compilation.",page=0)
    except Exception as exc:
        _failure(a, exc)
    native=dict.fromkeys("registration spawn entry exit driving steering wheel_rotation suspension reflections lods donor_clearance display_name".split(),"untested")
    return dict(schema=1,model=p["model"],measurements=a.data,issues=a.rows,native=native)
