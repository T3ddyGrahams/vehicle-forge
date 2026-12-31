"""Compile a transformed scene with rigid wheel and optional panel bindings."""
import math
import struct
from glb_geometry import primitive_streams
from automotive import sampler_uv
from meshlet_buffer import encode_meshlets
from position_buffer import encode_positions
from reference_fragment import append, VIRTUAL, PHYSICAL
from vehicle_scene import IDENTITY, affine, compose, point, cross
from vertex_attributes import normal_word, tangent_word, encode_uv
from vehicle_lighting import partition
from vehicle_glass import bind_windows, read_windows, write_windows

DRAWABLE_TIERS = (("_hi", 0), ("_mid", .025), ("", .08))
SECTION_INDEX_LIMIT = 65535


def scene_nodes(doc, config, *, with_owner=False):
    from wheel_assembly import assembly_node
    from wheel_topology import source_extra, source_assembly
    nodes=doc["nodes"]
    wheelmap={}
    for corner,spec in config["wheels"].items():
        wheelmap.setdefault(spec["node"],[]).append((corner,spec["point"]))
    native=config.get("wheel_source")=="native"
    wheel_meshes=set(config.get("wheel_meshes",[])) if native else set()
    anchors={}
    instances=[]
    active=set()
    def visit(i,parent,corner=None,owner=None):
        if i in active:
            raise ValueError("Cycle in scene graph")
        active.add(i)
        n=nodes[i]
        matrix=compose(parent,affine(n))
        if n.get("name") in wheelmap:
            roots=wheelmap[n["name"]]
            if len(roots)>1 and not native:
                raise ValueError("Merged wheel meshes require native wheels")
            for key,center in roots:
                anchors[key]=point(matrix,center)
                if key not in config.get("anchor_only",[]):
                    corner,owner=assembly_node(n.get("name"),key) or (key,"wheel")
        elif (extra:=source_assembly(n.get("name"))) is not None:
            corner,owner=extra,"wheel"
            if source_extra(n.get("name")):
                if extra in anchors:
                    raise ValueError(f"Ambiguous additional wheel station {extra}")
                local=n.get("extras",{}).get("pivot",[0.,0.,0.])
                if (not isinstance(local,(list,tuple)) or len(local)!=3
                        or not all(type(v) in (float,int) and math.isfinite(v) for v in local)):
                    raise ValueError(f"Invalid source wheel pivot {extra}")
                anchors[extra]=point(matrix,local)
        else:
            brake=assembly_node(n.get("name"),corner)
            if brake and brake[0] in config["wheels"]:
                corner,owner=brake
        if "mesh" in n and n.get("name") not in wheel_meshes and i not in config.get("ground_planes",[]):
            instances.append((i,matrix,corner,owner) if with_owner else (i,matrix,corner))
        for child in n.get("children",[]):visit(child,matrix,corner,owner)
        active.remove(i)
    orientation=affine({"rotation":config["orientation"]})
    for i in doc["scenes"][doc.get("scene",0)]["nodes"]:visit(i,orientation)
    return instances,anchors


def scene_instances(doc, config, reference, *, placement_only=False, with_nodes=False, with_node=False, wheel_scales=None, assembly=None):
    instances,anchors=scene_nodes(doc,config)
    from wheel_topology import PRIMARY, sockets
    mounts={m["bone"][6:]:m["centre"] for m in reference["wheel_mounts"]}
    other={m["bone"][6:] for m in reference.get("extra_wheel_mounts",())}
    stations=set(anchors)-PRIMARY
    if stations or any(c and c not in PRIMARY for _,_,c in instances):
        sockets(tuple(anchors))
        if (stations!=(other | (mounts.keys()-PRIMARY)) or
                any(c and c not in anchors for _,_,c in instances)):
            raise ValueError("Additional source axle or dual tyres require matching native wheel stations.")
        if config.get("wheel_source","imported")!="native":
            raise ValueError("Additional wheel stations require Donor Wheels to retain all native axles.")
    target={k:(x,z,-y) for k,(x,y,z) in mounts.items() if k in anchors}
    def delta(mapping,axis,left,right):
        return sum(mapping[k][axis] for k in left)-sum(mapping[k][axis] for k in right)
    track=delta(anchors,0,("lf","lr"),("rf","rr"))
    wheelbase=delta(anchors,2,("lf","rf"),("lr","rr"))
    if not track or not wheelbase:
        raise ValueError("The wheel anchors need a nonzero track and wheelbase")
    sx=delta(target,0,("lf","lr"),("rf","rr"))/track
    sz=delta(target,2,("lf","rf"),("lr","rr"))/wheelbase
    if min(sx,sz)<=0 or not math.isfinite(sx+sz):
        raise ValueError("Check front and left wheel positions. Axles are reversed.")
    scale=(sz,sz,sz) if config.get("uniform_fit") else (sx,abs(sx),sz)
    translation=[sum(target[k][i]-anchors[k][i]*scale[i] for k in anchors if k in PRIMARY)/4
                 for i in range(3)]
    placement=affine({"translation":translation,"scale":scale})
    if placement_only:return placement
    if assembly is not None:
        from wheel_assembly import visual_mounts
        wheel_scales=getattr(assembly,"scales",None)
        target={name[6:]:(x,z,-y) for name,(x,y,z) in visual_mounts(reference,assembly).items()}
    def place(matrix, corner):
        if corner and config.get("wheel_source", "imported")=="imported":
            # Keep each rotating assembly concentric with its own native hub.
            # A wheelbase correction must not turn a circular rim into an ellipse.
            radial=(wheel_scales or {}).get(corner,(scale[1],)*3)
            offset=[target[corner][j]-anchors[corner][j]*radial[j] for j in range(3)]
            return compose(affine({"translation":offset,"scale":radial}),matrix)
        return compose(placement,matrix)
    return [(i if with_nodes else doc["nodes"][i]["mesh"],place(m,corner),corner)
            + ((i,) if with_node else ())
            for i,m,corner in instances]


def compatible_samplers(material, row):
    """Keep the color UV contract; never sample a conflicting map at wrong coordinates."""
    pbr=material.get("pbrMetallicRoughness",{})
    base=pbr.get("baseColorTexture")
    metal=pbr.get("metallicRoughnessTexture")
    light=material.get("emissiveTexture")
    result=dict(material)
    notes=[]
    if base and metal and sampler_uv(base)!=sampler_uv(metal):
        result["pbrMetallicRoughness"]=dict(pbr)
        del result["pbrMetallicRoughness"]["metallicRoughnessTexture"]
        notes.append("Independent metallic/roughness UVs: using source scalar factors")
    if light and row["shader"]!="5a693bbe":
        result.pop("emissiveTexture")
    primary=base or metal or result.get("emissiveTexture")
    spec=material.get("_gtaSurface",{}).get("map")
    if spec and primary and sampler_uv(spec)!=sampler_uv(primary):
        result["_gtaSurface"]=dict(material["_gtaSurface"])
        del result["_gtaSurface"]["map"]
        notes.append("Independent specular UVs: using source scalar factors")
    else:
        primary=primary or spec
    coverage=material.get("_glassCoverage")
    if coverage and primary and sampler_uv(coverage)!=sampler_uv(primary):
        result.pop("_glassCoverage")
        notes.append("Independent opacity UVs: using diffuse alpha only")
    else:
        primary=primary or coverage
    normal=material.get("normalTexture")
    if normal and primary and sampler_uv(normal)!=sampler_uv(primary):
        result.pop("normalTexture")
        notes.append("Unbound normal sampler excluded from primary UV selection")
    return result,notes


def material_uv(material, streams):
    """Bake a common glTF texture transform into the shader's primary channel."""
    pbr = material.get("pbrMetallicRoughness", {})
    transforms = set()
    for ref in (pbr.get("baseColorTexture"), pbr.get("metallicRoughnessTexture"),
                material.get("emissiveTexture"), material.get("normalTexture"),
                material.get("_gtaSurface",{}).get("map"), material.get("_glassCoverage")):
        if not ref:
            continue
        ext = ref.get("extensions", {})
        if set(ext) - {"KHR_texture_transform"}:
            raise ValueError("Unsupported texture coordinate extension")
        transforms.add(sampler_uv(ref))
    if not transforms:
        return streams
    if len(transforms) != 1:
        raise ValueError("Separate sampler transforms require independent shader UV inputs")
    channel, (x, y), (sx, sy), angle = transforms.pop()
    key = f"TEXCOORD_{channel}"
    if key not in streams:
        raise ValueError(f"{material.get('name')}: missing {key}")
    c, s = math.cos(angle), math.sin(angle)
    return dict(streams, TEXCOORD_0=[(x+c*sx*u-s*sy*v, y+s*sx*u+c*sy*v)
                                     for u, v in streams[key]])


def reduce_indices(pts, normals, uv, indices, pivot, grid, *, keep_small=True, protected=None, locked=None):
    """Use the same progressive edge collapses for fitted views and native tiers."""
    from wheel_lod import simplify
    if protected:
        # Never collapse the grip into nearby dash trim, but keep reducing
        # the stationary portion of a mixed interior on its usual schedule.
        groups = partition(indices,dict.fromkeys(protected,True),False)
        reduced,previous = reduce_indices(pts,normals,uv,groups.get(False,[]),pivot,grid,
                                          keep_small=keep_small,locked=locked)
        fixed = groups.get(True,[])
        return list(reduced)+fixed,list(previous)+fixed
    previous = indices
    steps = [size for _, size in DRAWABLE_TIERS if 0 < size < grid] + [grid]
    # The standard tier widths are quality ceilings. An explicitly
    # requested custom grid is an exact reduction pass, e.g. for checking
    # that a moving panel cannot disappear without a diagnostic.
    standard = any(grid==width for _,width in DRAWABLE_TIERS if width>0)
    if standard and len(indices) and locked is None:
        from panel_lod import adaptive_steps
        steps,locked = adaptive_steps(pts,indices,pivot,steps,medium=DRAWABLE_TIERS[1][1],
                                      distant=DRAWABLE_TIERS[2][1],index_limit=SECTION_INDEX_LIMIT)
    for step in steps:
        previous = indices
        indices = simplify(pts, normals, uv, indices, pivot, step, keep_small=keep_small,locked=locked)
        if not len(indices):
            break
    return indices, previous


def component_bindings(rig, key, lamp, insert, region):
    """Preserve vertex ownership across fitting, LOD reduction and emission."""
    if rig is not None and key in rig.static_vertices:
        stationary=dict.fromkeys(rig.static_vertices[key],"chassis")
        lamp={**stationary,**(lamp or {})}
    if insert:
        lamp={**insert,**(lamp or {})}
    if region:
        if not region.isdisjoint(lamp or {}):
            raise ValueError("A steering surface is already assigned to a moving component")
        lamp={**(lamp or {}),**dict.fromkeys(region,"steeringwheel")}
    return lamp


def parts(doc,data,config,reference,grid,lamps=None,led_slots=None,*,panel_sections=None,assembly=None,trace=False,steering=None,rig=None,index_sink=None,detail=None):
    from panels import assignments, JOINTS
    bones={b["name"]:b["index"] for b in reference["drawable"]["skeleton"]}
    wheel_source = config.get("wheel_source", "imported")
    if wheel_source not in ("native", "imported"):
        raise ValueError(f"unknown wheel_source {wheel_source!r}")
    if wheel_source == "imported" and assembly is None:
        from wheel_assembly import plan
        assembly=plan(doc,data,config)
    from wheel_assembly import visual_mounts
    instances=scene_instances(doc,config,reference,with_nodes=True,assembly=assembly)
    mounts=visual_mounts(reference,assembly) if wheel_source == "imported" else {}
    selected=assignments(doc,config,instances) if rig is None else rig.selected
    joints=JOINTS if rig is None else rig.joints
    if steering is None:
        from seat_group import steering_primitives
        steering=steering_primitives(doc,data,config) if "steeringwheel" in bones else set()
    from steering_geometry import grip_fit
    correction=grip_fit(doc,data,config,reference) if steering else None
    if correction is not None:
        correction=correction.tolist()
    collapsed={}
    surviving=set()
    section=0
    for node,body_matrix,corner in instances:
        if rig is not None and node in rig.hidden:
            continue
        if corner and wheel_source == "native":
            continue
        mesh=doc["meshes"][doc["nodes"][node]["mesh"]]
        indices=mesh.get("_source_primitives",range(len(mesh["primitives"])))
        for index,prim in zip(indices,mesh["primitives"],strict=True):
            if corner and (node,index) not in assembly.bindings:
                continue
            region=getattr(steering,"regions",{}).get((node,index))
            is_steering=(node,index) in steering and not region
            m=compose(correction,body_matrix) if is_steering and correction is not None else body_matrix
            columns=list(zip(*(r[:3] for r in m[:3])))
            cof=[cross(columns[(i+1)%3],columns[(i+2)%3]) for i in range(3)]
            det=sum(x*y for x,y in zip(columns[0],cof[0]))
            if abs(det)<1e-12:raise ValueError("singular scene transform")
            pane=rig.panes.get((node,index)) if rig is not None else None
            role=None if corner else selected.get((node,index))
            if (is_steering or region) and (corner or role or pane):
                raise ValueError("Steering wheel and moving panel or road wheel share a source primitive")
            positions,normals,_,uv,ix=primitive_streams(doc,data,prim)
            if "COLOR_0" in prim.get("attributes",{}):
                from glb_geometry import vertex_colours
                uv["COLOR_0"]=vertex_colours(doc,data,prim["attributes"]["COLOR_0"],len(positions))
            if "material" in prim:
                uv=material_uv(doc["materials"][prim["material"]],uv)
            pts=[]
            for x,y,z in positions:
                a,b,c=point(m,(x,z,-y))
                pts.append((a,-c,b))
            ns=[]
            for n in normals:
                a,b,c=(sum(cof[j][k]*n[j] for j in range(3))/det for k in range(3))
                length=math.hypot(a,b,c)
                ns.append((a/length,-c/length,b/length))
            if region and correction is not None:
                from grip_regions import correct_region
                correct_region(pts,ns,region,correction,native=True)
            if det<0:ix[1::3],ix[2::3]=ix[2::3],ix[1::3]
            lamp = None if corner or not lamps else lamps.get((node,index))
            leds = None if corner or not led_slots else led_slots.get((node,index))
            previous_ix = ix
            insert = rig.fixed_glass.get((node,index)) if rig is not None else None
            cabin = getattr(rig,"cabin",{}).get((node,index))
            slot_id=prim["material"]
            # Keep alpha and emissive boundaries at source resolution. Paint
            # sheets and shared panel islands need their original seam IDs
            # until after the joint and surface partitions below.
            panel=detail if grid and detail and not (corner or pane or is_steering) else None
            preserve=panel and (slot_id not in panel.opaque or slot_id in panel.shell)
            if grid and not pane and not insert and not cabin and not preserve and (corner or not (lamp or leds or is_steering)):
                pivot = mounts["wheel_"+corner] if corner else None
                ix,previous_ix=reduce_indices(pts,ns,uv.get("TEXCOORD_0"),ix,pivot,grid,keep_small=not role,protected=region)
            elif (panel and lamp and len(lamp)<len(pts) and not (role or insert or preserve or region)
                  and not getattr(rig,"static_vertices",{}).get((node,index))):
                # An isolated lamp insert in a large opaque trim mesh must
                # preserve its exact mask without freezing the remaining LOD.
                protected = set(lamp).union(leds or ())
                ix,previous_ix=reduce_indices(pts,ns,uv.get("TEXCOORD_0"),ix,None,grid,protected=protected)
            binding = "steeringwheel" if is_steering else (pane or "chassis")
            if role:
                binding=joints[role]
                if binding not in bones:
                    raise ValueError(f"{role} needs joint {binding}")
                simplified_away=not ix
                if simplified_away:
                    # Keep small trim such as a handle attached to its panel.
                    # A whole panel lost to simplification is still a fit error.
                    collapsed[role]=index
                    ix=previous_ix
            if corner:
                binding=assembly.bindings[node,index]+"_"+corner
                if binding not in bones:
                    raise ValueError(f"Missing assembly joint {binding}")
            lamp=component_bindings(rig,(node,index),lamp,insert,region)
            # A shared paint/trim mesh can span doors, independent glass,
            # lamps and the static shell. Split on the unmodified source IDs
            # before reducing the solid portions of each moving part.
            compared = [] if index_sink is not None else None
            groups = partition(ix,lamp,binding)
            for joint, slot, faces in ((joint, slot, faces) for joint, triangles in groups.items()
                                       for slot, faces in partition(triangles,leds,prim["material"]).items()):
                if (panel and (insert or preserve) and slot in panel.opaque
                        and (joint=="chassis" or joint in joints.values())):
                    faces=panel.reduce(pts,ns,uv.get("TEXCOORD_0"),faces,bones[joint],grid)
                if compared is not None:
                    compared.extend(faces)
                for at in range(0,len(faces),SECTION_INDEX_LIMIT):
                    batch=faces[at:at+SECTION_INDEX_LIMIT];used=list(dict.fromkeys(batch))
                    local={old:new for new,old in enumerate(used)}
                    if role and joint == binding:
                        if not simplified_away:
                            surviving.add(role)
                        if panel_sections is not None:
                            panel_sections.setdefault(role,[]).append(section)
                    section+=1
                    streams={k:[v[i] for i in used] for k,v in uv.items()}
                    if trace:
                        # Keep identity through glass splitting and deferred emission.
                        # This transient stream never enters the vertex buffer.
                        streams["_origin"]=[(node,index,prim["material"])]*len(used)
                        if cabin and joint=="chassis":
                            # An identified fixed panel must not be captured
                            # later by a nearby unused donor window record.
                            streams["_stationaryGlass"]=[v in cabin for v in used]
                    item=([pts[i] for i in used],[ns[i] for i in used],streams,
                          [local[k] for k in batch],bones[joint],slot)
                    if (rig is not None and detail and joint=="chassis" and slot==slot_id
                            and slot in detail.opaque and slot not in detail.shell
                            and len(batch)==len(faces) and not (corner or role or pane or insert
                            or cabin or lamp or leds or region or is_steering)
                            and doc["materials"][slot].get("doubleSided") is not False):
                        from undertray import expose
                        item=expose(item,rig,SECTION_INDEX_LIMIT)
                    yield item
            if compared is not None:
                index_sink(node,index,compared)
    for role,index in collapsed.items():
        if role not in surviving:
            raise ValueError(f"{role} primitive {index} disappeared at LOD grid {grid}")


def emission_colours(f, lod, template):
    """Read COLOR0 from the selected emission template before replacing this LOD.

    The native generic emitter can be an instrument surface in another
    model, with no joint stream. Prefer the actual lamp joint when present.
    Keep each UNORM word intact, including the per-tier blue and alpha.
    """
    from collections import Counter, defaultdict
    from panels import word
    samples = defaultdict(Counter)
    level = f.ptr(f.draw+80+8*lod)
    for i in range(word(f.v,level+8)):
        model = f.ptr(f.ptr(level)+8*i)
        for j in range(word(f.v,model+16)):
            if word(f.v,f.ptr(model+32)+2*j) != template:
                continue
            geom = f.ptr(f.ptr(model+8)+8*j)
            vb = f.ptr(geom+8)
            decl = f.ptr(vb+64)
            if not f.v[decl+208+24]:
                continue
            count = word(f.v,decl+312,"Q") >> 10
            base = word(f.v,vb+24,"Q") - PHYSICAL
            length = word(f.v,vb+8,"I")*4
            colour = word(f.v,decl+24*4,"I")
            if (not count or not 0 <= base <= len(f.p)-length or not 128 <= colour <= length-count*4
                    or f.v[decl+208+24] != 4 or f.v[decl+260+24] != 28
                    or word(f.p,base+4,"I") != ((colour//2)<<8 | 0x26) or colour%2):
                raise ValueError("Invalid native emission colour stream")
            width = f.v[decl+208+20]
            joint = word(f.v,decl+20*4,"I")
            if width and (width not in (1,2) or not 128 <= joint <= length-width*count):
                raise ValueError("Invalid native emission joint stream")
            for k in range(count):
                pos = base+colour+4*k
                rgba = bytes(f.p[pos:pos+4])
                samples[None][rgba] += 1
                if width:
                    bone = word(f.p,base+joint+width*k,"B" if width==1 else "H")
                    samples[bone][rgba] += 1
    return {bone: counts.most_common(1)[0][0] for bone, counts in samples.items()}


def emission_streams(channels, colours, bone, count):
    """Emit the native tier mask and an independent neutral RGB multiplier.

    COLOR1 in an opaque body section can contain panel indices or masks. On
    static emitters its components instead modulate the imported sRGB sampler.
    The actual warm, cool or authored colour belongs in the sampler exactly once.
    """
    if channels.get(1,())[:3] != (24,4,0x26):
        raise ValueError("Incompatible emission vertex colour stream")
    unit = b"\xff" * 4
    payload = {1: colours.get(bone, colours.get(None, unit))*count}
    if 12 in channels:
        if channels[12][:3] != (25,4,0x26):
            raise ValueError("Incompatible emission modulation stream")
        payload[12] = unit * count
    return payload


def rigid_template(f, level):
    """Choose a rigid section from this model, independent of render order."""
    v=f.v
    model=f.ptr(f.ptr(level))
    array=f.ptr(model+8)
    count,capacity=struct.unpack_from("<HH",v,model+16)
    if not 0<count<=capacity or array+8*count>len(v):
        raise ValueError("Invalid native geometry table")
    for j in range(count):
        geom=f.ptr(array+8*j)
        vb=f.ptr(geom+8)
        decl=f.ptr(vb+64)
        if decl+320>len(v):
            raise ValueError("Truncated native vertex declaration")
        # Slot 8 must be a single joint. A weighted section has a vector
        # of indices here, an unskinned accessory can have none.
        if (v[decl+208+20],v[decl+260+20]) not in {(1,62),(2,57)}:
            continue
        if not all(v[decl+208+channel] for channel in (0,4,9,24,25,28,29,33)):
            continue
        start=struct.unpack_from("<Q",v,vb+24)[0]-PHYSICAL
        if start<0 or start+128>len(f.p):
            raise ValueError("Invalid native vertex address")
        owner=struct.unpack_from("<I",f.p,start+4*8)[0]
        if owner&255 or (owner>>8)*2!=struct.unpack_from("<I",v,decl+4*20)[0]:
            raise ValueError("Mismatched native joint declaration")
        return model,geom
    raise ValueError("No compatible rigid geometry in the native model")


class DrawableWriter:
    def __init__(self,f,slot_base):
        self.f=f;self.slot_base=slot_base
        self.damage=None
        self.detail=None
        self.rig=None
        self.deformation=None
        self.joint_deformation={}
        self.pane_samples={}
        self.pane_exteriors={}
        self.high_glass={}
        self.surface_slots=set()
        self.vehicle_channels={}
        self.rim_sections=set()
        self.emission_colours={}
        self.digests=set()
        self.level=f.ptr(f.draw+80)
        self.model,self.geom=rigid_template(f,self.level)
        self.vb=f.ptr(self.geom+8);self.holder=f.ptr(self.geom+64);self.ib=f.ptr(self.holder)
        self.decl=f.ptr(self.vb+64)
        self.start=struct.unpack_from("<Q",f.v,self.vb+24)[0]-PHYSICAL
        self.header=bytes(f.p[self.start:self.start+128])
        words=struct.unpack_from("<20I",self.header)
        self.channels={}
        for ch in range(52):
            width=f.v[self.decl+208+ch]
            if not width:continue
            offset=struct.unpack_from("<I",f.v,self.decl+4*ch)[0]
            slot,=[i for i,w in enumerate(words) if (w>>8)*2==offset]
            self.channels[slot]=(ch,width,words[slot]&255,bytes(f.p[self.start+offset:self.start+offset+width]))
        if self.channels[8][1] not in (1,2):raise ValueError("expected rigid bone stream")

    def buffer(self,template,data):
        f=self.f
        desc=f.clone(template,80)
        f.link(desc+40,f.clone(f.ptr(template+40),32))
        struct.pack_into("<I",f.v,desc+8,len(data)//4)
        struct.pack_into("<Q",f.v,desc+24,PHYSICAL+append(f.p,data,16))
        return desc

    def geometry(self,pts,ns,uv,ix,bone,family=None):
        f=self.f;count=len(pts)
        vertices=bytearray(self.header);quant,packed=encode_positions(pts);vertices[96:128]=quant
        normal=bytearray();tangent=bytearray()
        from surface_frame import tangents
        frames=tangents(pts,ns,uv.get("TEXCOORD_0"),ix)
        for (x,y,z),frame in zip(ns,frames,strict=True):
            normal.extend(struct.pack("<I",normal_word((x,y,z),0)))
            tangent.extend(struct.pack("<I",tangent_word(frame)))
        joint_width=max(self.channels[8][1],2 if bone>255 else 1)
        payload={0:packed,2:normal,11:tangent,8:bone.to_bytes(joint_width,"little")*count}
        if "_finish" in uv:
            from native_finishes import finish_streams
            payload.update(finish_streams(self.channels,uv["_finish"],count))
            # Both texture layers receive the source sampler transform.
            if "TEXCOORD_0" in uv and 4 in self.channels:
                uv["TEXCOORD_1"]=uv["TEXCOORD_0"]
        if family == 0x412da645:
            # The body template stores part indices and masks in COLOR0.
            # Stock standard opaque sections use UNORM colour here instead.
            if self.channels.get(1,())[:3] != (24,4,0x26):
                raise ValueError("Incompatible opaque vertex colour stream")
            payload[1] = b"".join(uv["COLOR_0"]) if "COLOR_0" in uv else b"\xff"*(4*count)
        if family == 0x29648098:
            from signal_lamps import vertex_streams
            payload.update(vertex_streams(self.channels,self.high_detail,count))
        if family == 0x5a693bbe:
            if self.emission_colours is None:
                self.emission_colours=emission_colours(f,self.emission_lod,self.emission_template)
            payload.update(emission_streams(self.channels,self.emission_colours,bone,count))
        if getattr(self,"damage",None) is not None:
            payload[17]=self.damage.encode(bone,pts,wheel=bone in self.wheel_samples)
        elif bone in self.joint_deformation:
            from donor_deformation import transfer
            payload[17]=transfer(self.joint_deformation,bone,pts)
        elif self.deformation is not None:
            from donor_deformation import transfer
            payload[17]=transfer(self.deformation,bone,pts)
        promoted_uv=set()
        for k,slot in enumerate((3,4,14,15)):
            if slot in self.channels:
                values=uv.get(f"TEXCOORD_{k}",[(0.,0.)]*count)
                fmt=self.channels[slot][2]
                if fmt==0x28 and any(not -32768<=round(x*8192)<=32767 for pair in values for x in pair):
                    fmt=0x42
                    promoted_uv.add(slot)
                payload[slot]=encode_uv(values,fmt)
            elif f"TEXCOORD_{k}" in uv:raise ValueError("reference cannot represent source UV channel")
        decl=f.clone(self.decl,320)
        omitted=0
        channels=self.channels
        from vehicle_glass import GLASS_SHADER
        if family==GLASS_SHADER:
            from glass_attributes import CHANNELS, fixed_streams, transferred
            pane = self.pane_samples.get(bone)
            payload.update(transferred(pane,pts,ns,exterior=self.pane_exteriors.get(bone),indices=ix)
                           if pane is not None else fixed_streams(pts,ns))
            channels=self.channels.copy()
            for slot,ch in CHANNELS.items():
                if slot in channels:
                    if channels[slot][:3]!=(ch,4,0x26):
                        raise ValueError("Incompatible glass attribute layout")
                    continue
                if f.v[decl+208+ch]:
                    raise ValueError("Conflicting native pane channel")
                channels[slot]=(ch,4,0x26,b"")
                f.v[decl+208+ch]=4
                f.v[decl+260+ch]=28
                omitted-=4
            channels=dict(sorted(channels.items(),key=lambda item:item[1][0]))
        for slot,(ch,width,fmt,default) in channels.items():
            if family==0x29648098 and slot in (11,13,14,15):
                # Match the stock rigid LED declaration. Unused slots have
                # no descriptor and a default offset into the header.
                struct.pack_into("<I",vertices,slot*4,0)
                struct.pack_into("<I",f.v,decl+4*ch,128)
                f.v[decl+208+ch]=f.v[decl+260+ch]=0
                promoted_uv.discard(slot)
                omitted+=width
                continue
            if slot in promoted_uv:
                width,fmt=8,0x42
                f.v[decl+208+ch]=8
                f.v[decl+260+ch]=16
            if slot==8 and joint_width!=width:
                width=joint_width
                f.v[decl+208+ch]=2
                f.v[decl+260+ch]=57
            raw=payload.get(slot)
            if raw is None:raw=default*count
            if len(raw)!=width*count:raise ValueError("stream width disagreement")
            start=append(vertices,raw,4)
            struct.pack_into("<I",vertices,slot*4,(start//2)<<8|fmt)
            struct.pack_into("<I",f.v,decl+4*ch,start)
        append(vertices,b"",4)
        key=struct.unpack_from("<Q",f.v,decl+312)[0]
        struct.pack_into("<Q",f.v,decl+312,(count<<10)|((key&1023)+4*(joint_width-self.channels[8][1]+4*len(promoted_uv)-omitted)))
        vb=self.buffer(self.vb,vertices);f.link(vb+64,decl)
        indices=encode_meshlets(pts,ix,joint_width=joint_width);ib=self.buffer(self.ib,indices)
        holder=f.clone(self.holder,16);f.link(holder,ib)
        groups,faces,entries=struct.unpack_from("<III",indices)
        struct.pack_into("<HHI",f.v,holder+8,groups&65535,faces,entries<<8|f.v[holder+12])
        geom=f.clone(self.geom,80);f.link(geom+8,vb);f.link(geom+64,holder)
        import mmh3
        digest=mmh3.hash64(bytes(vertices)+indices,signed=False)[0]
        while digest in self.digests:digest=(digest+1)&0xffffffffffffffff
        self.digests.add(digest)
        struct.pack_into("<Q",f.v,geom+48,digest)
        return geom,(tuple(map(min,zip(*pts))),tuple(map(max,zip(*pts))))

    def encode_section(self,item):
        pts,ns,uv,ix,bone,slot=item
        f=self.f
        shader=f.ptr(f.ptr(f.group+16)+8*(self.slot_base+slot))
        family=struct.unpack_from("<I",f.v,shader)[0]
        origin=uv.pop("_origin",None)
        uv.pop("_stationaryGlass",None)
        undertray=uv.pop("_undertrayBack",None)
        if undertray is not None:
            from undertray import verified_backs
            back_count=verified_backs(pts,ns,ix,undertray)
        if slot in getattr(self,"surface_slots",()):
            if not origin or family not in (0x4aa38282,0x476ac73a):
                raise ValueError("Missing vehicle surface primitive or shader")
            uv["_finish"]=self.vehicle_channels.get(slot) or (
                "rim" if origin[0][:2] in self.rim_sections else "gloss")
        g,b=self.geometry(pts,ns,uv,ix,bone,family)
        if origin:
            self.section_sources[g]=(*origin[0],slot,bone,len(pts),len(ix)//3)
            if undertray is not None:
                self.section_backs[g]=back_count
        return VIRTUAL+g,self.slot_base+slot,b,bone

    def level_data(self,sections, *, include_root=False):
        f=self.f
        count=len(sections)
        if not 0<count<65536:raise ValueError("invalid geometry count")
        geometry,materials,bounds,section_bones=zip(*sections)
        model=f.clone(self.model,64)
        from native_palette import section_masks
        palette_count=struct.unpack_from("<H",f.v,self.geom+44)[0]
        if palette_count != self.skeleton_count or palette_count % 256 != f.v[model+48]:
            raise ValueError("unsupported reference skeleton palette")
        masks=b"".join(j if isinstance(j,bytes) else
                       section_masks([j],palette_count,f.v[model+49],include_root=include_root or j in self.wheel_samples)
                       for j in section_bones)
        f.link(model+40,append(f.v,masks))
        f.link(model+8,append(f.v,struct.pack("<"+"Q"*count,*geometry)))
        struct.pack_into("<HH",f.v,model+16,count,count)
        struct.pack_into("<H",f.v,model+54,count)
        f.link(model+32,append(f.v,struct.pack("<"+"H"*count,*materials)))
        lo=tuple(map(min,zip(*(b[0] for b in bounds))));hi=tuple(map(max,zip(*(b[1] for b in bounds))))
        raw=b"".join(struct.pack("<4f4f",*a,0,*b,0) for a,b in [(lo,hi),*bounds])
        f.link(model+24,append(f.v,raw))
        table=append(f.v,struct.pack("<Q",VIRTUAL+model))
        level=append(f.v,struct.pack("<QHHI",VIRTUAL+table,1,1,0))
        return level,lo,hi,bounds

    def replace(self,doc,data,config,reference,grid,lamps=None,led_slots=None,*,assembly=None,steering=None):
        f=self.f
        skeleton=reference["drawable"]["skeleton"]
        from native_finishes import rim_primitives
        self.rim_sections=rim_primitives(assembly)
        if steering is None:
            from seat_group import steering_primitives
            steering=steering_primitives(doc,data,config)
        self.section_sources={}
        self.section_backs={}
        self.retained_sections={}
        self.skeleton_count=len(skeleton)
        self.wheel_samples={}
        self.panel_sections={}
        self.hinges={}
        donor=config.get("donor","phoenix")
        preserve=config.get("retain_donor_windows",False)
        if donor=="deviant" and not preserve:
            raise ValueError("Deviant requires retained donor glass")
        from panels import alignment, JOINTS, mapping, read_groups
        rig=getattr(self,"rig",None)
        roles=config.get("panels",{}) if rig is None else rig.joints
        names=JOINTS if rig is None else rig.joints
        if roles:
            if rig is not None:
                from articulation import verify_links
                joints=verify_links(skeleton,read_groups(f,skeleton),names)
            else:
                joints=mapping(skeleton,read_groups(f,skeleton),donor)
        bones={b["name"]:b["index"] for b in reference["drawable"]["skeleton"]}
        windows=read_windows(f.v)
        source_windows=windows.copy()
        inserts=getattr(self.damage,"inserts",()) if rig is not None else ()
        if rig is not None:
            from articulation import window_links
            self.window_links=window_links(f,skeleton,windows,common=getattr(self.damage,"windows",None))
        if config.get("wheel_source", "imported" if config.get("wheels") else None) == "imported":
            from donor_deformation import wheel_bindings
            self.wheel_samples = wheel_bindings(donor, skeleton, assembly.render_joints if assembly else None)
        from donor_profiles import FIXED_PROFILES
        spatial=getattr(self,"damage",None) is not None
        if spatial or donor in FIXED_PROFILES or preserve or config.get("panels") or self.wheel_samples:
            from donor_deformation import bindings
            if self.channels.get(17,())[:3]!=(33,8,0x42):
                raise ValueError("Unexpected donor deformation channel")
        if preserve:
            from donor_sections import retain
            extra=retain(f,donor,windows,skeleton)
            self.retained_sections={g-VIRTUAL:slot for rows in extra.values() for g,slot,_,_ in rows}
        self.window_slots={}
        from native_materials import group_cutouts, select_template
        shaders=reference["drawable"]["shaders"]
        emission_slot=None
        if any(s["name_hash"]=="5a693bbe" for s in shaders):
            emission_slot=shaders.index(select_template(shaders,"5a693bbe",f))
        bounds_by_level=[]
        for lod in range(4):
            at=f.draw+80+8*lod
            if struct.unpack_from("<Q",f.v,at)[0]:
                # Each present native LOD owns its model list and buffer descriptors.
                # bind_windows may split glass onto its own joints. Only replace
                # the chassis and selected panel records on this path.
                self.emission_template=emission_slot
                self.emission_lod=lod
                self.emission_colours=None if emission_slot is not None else {}
                self.joint_deformation = {}
                if not spatial and donor in FIXED_PROFILES:
                    from donor_deformation import fixed_bindings
                    self.joint_deformation = fixed_bindings(f, lod, donor, skeleton)
                elif not spatial and config.get("panels") and not preserve:
                    self.joint_deformation = bindings(f, lod, donor, skeleton, panel_roles=config["panels"])
                self.joint_deformation.update(self.wheel_samples)
                if steering and ("steeringwheel" not in bones or 17 not in self.channels):
                    raise ValueError("Donor LOD lacks native steering wheel support")
                if steering and not spatial:
                    from donor_deformation import steering_binding
                    self.joint_deformation.update(steering_binding(f,lod,donor,skeleton))
                items=parts(doc,data,config,reference,grid,lamps,led_slots,assembly=assembly,trace=True,steering=steering,rig=rig,
                            detail=getattr(self,"detail",None))
                if preserve:
                    if not spatial:
                        self.deformation=bindings(f,lod,donor,skeleton)
                    encoded=[self.encode_section(item) for item in items]
                    slots=dict.fromkeys(windows,len(encoded))
                    encoded.extend(extra[lod])
                elif rig is not None:
                    from vehicle_glass import planned_windows
                    from glass_attributes import exterior_directions, samples
                    if inserts:
                        from quarter_glass import templates
                        original_links=window_links(f,skeleton,source_windows,common=self.damage.windows)
                        present={**original_links,**{s.child:s.name for s in inserts if s.child in source_windows}}
                        donor_panes=samples(f,lod,source_windows,present,bones)
                        templates_by_child,self.window_links,self.pane_samples=templates(
                            source_windows,original_links,donor_panes,bones,inserts,base=grid==dict(DRAWABLE_TIERS)[""])
                        windows.update(templates_by_child)
                    else:
                        self.pane_samples=samples(f,lod,source_windows,self.window_links,bones)
                        templates_by_child=source_windows
                    # Only joint/child pairs verified across every native tier
                    # can reuse a direction. The chosen shatter skin and the
                    # attributes written on both sides must use the same one.
                    self.pane_exteriors=exterior_directions(self.pane_samples,high=self.high_glass)
                    controls=config.get("articulation",{})
                    encoded,slots=planned_windows(items,f,self.slot_base,bones,windows,self.encode_section,
                          self.window_links,outward=self.pane_exteriors,excluded=rig.static_panes,
                          traces=rig.pane_traces,
                          fallback=controls.get("mode","auto")=="auto" and not controls.get("parts"))
                    if any(s.child not in slots for s in inserts):
                        raise ValueError("Missing visual section for fixed side glass")
                    from glass_fracture import from_section
                    for child, slot in slots.items():
                        frame=rig.details.get(self.window_links[child],{}).get("upperFrame")
                        windows[child]=from_section(f,templates_by_child[child],encoded[slot],framed=frame)
                else:
                    encoded,slots=bind_windows(items,f,self.slot_base,bones,windows,self.encode_section)
                group_cutouts(encoded, f, self.slot_base, doc.get("materials", ()))
                level,lo,hi,bounds=self.level_data(encoded,include_root=preserve)
                sections={}
                if roles:
                    by_joint={bones[joint]:role for role,joint in names.items() if joint in bones}
                    for index,(_,_,_,joint) in enumerate(encoded):
                        if isinstance(joint,int) and joint in by_joint:
                            sections.setdefault(by_joint[joint],[]).append(index)
                    if sections.keys()!=roles.keys():
                        raise ValueError("Missing or unselected moving panels")
                if bounds_by_level and (sections!=self.panel_sections or slots!=self.window_slots):
                    raise ValueError("Inconsistent panel or glass assignments across drawable LODs")
                self.panel_sections=sections
                self.window_slots=slots
                for role,ids in sections.items():
                    pivot=rig.details[role]["pivot"] if rig is not None else joints[names[role]]["pivot"]
                    self.hinges[role]=alignment(role,pivot,[bounds[i] for i in ids])
                f.link(at,level)
                bounds_by_level.append(bounds)
        if not bounds_by_level:
            raise ValueError("Missing drawable levels")
        write_windows(f.v,windows,self.window_slots)
        self.unmatched_windows=sorted(windows.keys()-self.window_slots.keys())
        self.streaming_rows(bounds_by_level)
        lo=tuple(map(min,zip(*(a for level in bounds_by_level for a,b in level))))
        hi=tuple(map(max,zip(*(b for level in bounds_by_level for a,b in level))))
        center=tuple((a+b)/2 for a,b in zip(lo,hi))
        struct.pack_into("<4f",f.v,f.draw+32,*center,math.dist(center,hi))
        struct.pack_into("<3f",f.v,f.draw+48,*lo);struct.pack_into("<3f",f.v,f.draw+64,*hi)
        return len(bounds)


    def streaming_rows(self,bounds_by_level):
        # Version 3: level -> model -> geometry -> spatial texture-streaming elements.
        # Layout follows OpenRage geometry/cut and geometry_replace.
        f=self.f
        table=f.ptr(f.draw+176)
        if f.v[f.draw+184]!=3:
            raise ValueError("unrecognized drawable streaming table")
        levels=len(bounds_by_level)
        count=len(bounds_by_level[0])
        if any(len(level)!=count for level in bounds_by_level):
            raise ValueError("Inconsistent section counts across streaming levels")
        density=bytes(f.v[f.ptr(table):f.ptr(table)+16])
        boxes=b"".join(struct.pack("<20f",*lo,0,*hi,0,1,0,0,0,0,1,0,0,0,0,1,0)
                       for bounds in bounds_by_level for lo,hi in bounds)
        def ranges(n,width):
            return b"".join(struct.pack("<HH",i*width,(i+1)*width) for i in range(n))
        n=count*levels
        for row,(raw,items) in enumerate(((density*n,4*n),(ranges(levels,1),levels),
                (ranges(levels,count),levels),(ranges(n,1),n),(boxes,n))):
            field=table+16*row
            f.link(field,append(f.v,raw))
            struct.pack_into("<HHI",f.v,field+8,items,items,0)
