"""Private 1.0.2.1 structural readback. A passing result says nothing about runtime assembly."""
import struct
import numpy as np
from vehicle_glass import WINDOW_BONES, geometry_slot, is_glass, read_windows
from glass_attributes import STREAM_REVISION, read_attributes

REQUIRED = {"chassis", "steeringwheel", "seat_dside_f", "seat_pside_f",
            "wheel_turn_lf", "wheel_turn_rf"} | {
    part+"_"+corner for part in ("wheel","caliper","brakedisc") for corner in ("lf","rf","lr","rr")}


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def claim_buffers(owners, lod, section, geometry, ptr):
    """The engine relocates these descriptors in place on first use."""
    vb=ptr(geometry+8,80)
    decl=ptr(vb+64,320)
    holder=ptr(geometry+64,16)
    ib=ptr(holder,64)
    owner=f"LOD {lod} section {section}"
    for address in (geometry,vb,decl,ptr(vb+40,32),holder,ib,ptr(ib+40,32)):
        if address in owners:
            raise ValueError(f"Shared drawable allocation at {address:#x} in {owners[address]} and {owner}")
        owners[address]=owner
    return vb,decl


def verify_pose(parents, local, inverse):
    # The fourth column includes native tags. Only the 4x3 affine data are floats.
    check(len(parents)>0 and local.shape==inverse.shape==(len(parents),4,3),"Incomplete bind pose")
    check(np.isfinite(local).all() and np.isfinite(inverse).all(),"Non-finite bind pose")
    world=np.tile(np.eye(4),(len(parents),1,1))
    inv=world.copy()
    world[:,:,:3]=local
    inv[:,:,:3]=inverse
    for i,parent in enumerate(parents):
        if i==0:
            check(parent==65535,"Invalid chassis root")
        else:
            check(0<=parent<i,f"Missing or cyclic parent at joint {i}")
            world[i]=world[i]@world[parent]
    error=np.abs(world@inv-np.eye(4))
    check(np.isfinite(error).all() and error.max()<.001,
          f"Invalid parent or inverse bind at joint {error.max((1,2)).argmax()}")
    return world


def check_windows(v, group, windows, materials, joints, layout, mapping=WINDOW_BONES):
    for child,record in windows.items():
        slot=geometry_slot(record)
        check(slot<len(joints),
              f"Glass child {child} targets section {slot} of {len(joints)} sections (zero-based)")
        material=struct.unpack_from("<H",v,materials+2*slot)[0]
        check(is_glass(v,group,material),f"Glass child {child} targets non-glass section {slot}")
        check(layout[joints[slot]][0]==mapping.get(child),
              f"Glass child {child} targets the wrong joint in section {slot}")


WHEELS={"wheel_"+corner for corner in ("lf","rf","lr","rr")}
ASSEMBLY=WHEELS | {"caliper_"+corner for corner in ("lf","rf","lr","rr")}


WHEEL_SECTIONS = ASSEMBLY | {role+"_"+corner for role in ("spacer_wheel","hub","camber")
                              for corner in ("lf","rf","lr","rr")}


def check_axle_links(layout, world, render_joints=None):
    """Check the four-wheel suspension contract after validating the parent graph."""
    from wheel_assembly import CORNERS
    by_name = {}
    needed = REQUIRED | {"hub_"+corner for corner in CORNERS}
    if render_joints is not None:
        from wheel_assembly import rolling_joints
        check(render_joints == rolling_joints(row[0] for row in layout),
              "Invalid wheel rendering joints for this donor")
        needed.update(render_joints.values())
    for i, (name, _, _) in enumerate(layout):
        if name in needed:
            check(name not in by_name, "Ambiguous mechanical joint "+name)
            by_name[name] = i
    missing = needed - by_name.keys()
    check(not missing, "Missing mechanical joints "+", ".join(sorted(missing)))
    wheels = {}
    for corner in sorted(CORNERS):
        wheel, hub, disc, caliper = (by_name[role+"_"+corner]
                                     for role in ("wheel","hub","brakedisc","caliper"))
        carrier = layout[wheel][1]
        check(carrier == layout[hub][1] == layout[caliper][1] and layout[disc][1] == hub,
              f"Wrong rotating hub or stationary caliper parent at {corner}")
        if corner.endswith("f"):
            turn = by_name["wheel_turn_"+corner]
            ancestor = carrier
            while ancestor != turn and ancestor != 65535:
                ancestor = layout[ancestor][1]
            check(ancestor == turn, "Wheel assembly outside its steering chain at "+corner)
        owners = [wheel,hub,disc,caliper]
        if render_joints is not None:
            visual = by_name[render_joints[corner]]
            check(layout[visual][1] == carrier, f"Independent visual suspension at {corner}")
            owners.append(visual)
        centres = world[owners,3,:3]
        wheels[corner] = centres[0]
        axes = world[owners,0,:3]
        lengths = np.linalg.norm(axes,axis=1)
        check(np.all(lengths > 0), "Degenerate axle basis at "+corner)
        # Native right sockets may face outward and brake leaves may be scaled.
        # Neither changes the spindle line. Use the existing bind readback precision.
        directions = axes/lengths[:,None]
        check(np.allclose(np.abs(directions @ directions[0]), 1, atol=1e-5, rtol=0),
              "Inconsistent axle direction at "+corner)
        radial = np.cross(centres[1:]-centres[0],directions[0])
        check(np.linalg.norm(radial,axis=1).max() < .001, "Off-axis brake or hub pivot at "+corner)
    check(all(wheels["l"+end][0] < wheels["r"+end][0] for end in "fr")
          and all(wheels[side+"f"][1] > wheels[side+"r"][1] for side in "lr"),
          "Reversed or collapsed wheel track or wheelbase")


def check_wheel_owner(bone, width, fmt, values):
    check(fmt == {1:62, 2:57}[width] and bone < 1 << (width*8),
          f"Invalid rigid format for wheel joint {bone}")
    check(np.all((values & 0xffff) == (0x8000 | bone)),
          f"Wrong deformation binding for wheel joint {bone}")


def check_meshlet_joints(index_data, vertex_data, width, count, joint):
    """Replay the rigid mesh shader fetch from the two independent GPU buffers."""
    check(len(index_data) >= 12 and len(vertex_data) >= 128, "Missing GPU geometry header")
    header, faces, entries = struct.unpack_from("<3I", index_data)
    groups = header & 0x1ffff
    mode = (header >> 17) & 0xfff
    check((header & 0x60000000) != 0x60000000 and mode in (0, 1)
          and 1 << mode == width, "Meshlet joint stride disagrees with vertex declaration. "
          "Windows or lights may disappear. Open the source project and use Compile & Install")
    remap = 12 + groups*16 + faces*4
    check(groups and faces and entries and remap+2*entries <= len(index_data),
          "Invalid meshlet remap extent")
    # Use the actual indexed vertices and the shader's aligned slot offset.
    refs = np.frombuffer(index_data, "<u2", entries, remap)
    slot = struct.unpack_from("<I", vertex_data, 8*4)[0]
    start = (slot >> 7) & 0x1fffffc
    check(int(refs.max()) < count and 128 <= start <= len(vertex_data)-(count << mode),
          "Meshlet references an invalid vertex or joint stream")
    joints = np.frombuffer(vertex_data, "<u2" if mode else "u1", count, start)
    check((joints[refs] == joint).all(), f"Mesh shader reads a different joint than {joint}")


def check_wheel_sections(names, source, components=None, render_joints=None, carriers=None):
    wheels=set(render_joints.values()) if render_joints else WHEELS
    found=WHEEL_SECTIONS.intersection(names)
    if source=="imported":
        check(wheels<=found,"Missing imported wheel sections: "+", ".join(sorted(wheels-found))+
              ". Check Wheel Source and the four mesh roots.")
        if components is not None:
            fixed=set(carriers.values()) if carriers else ASSEMBLY-WHEELS
            expected=wheels | fixed if "calipers" in components else wheels
            check(found==expected,"Unexpected or missing imported wheel or caliper sections")
    elif source=="native":
        check(not found,"Imported wheel geometry remains in donor wheel mode")
    else:
        raise ValueError("Invalid wheel source")


def inspect_fragment(raw, *, panel_sections=None, donor="phoenix", native_tier=None, retained_tier=None, fixed_tier=None, lamp_levels=None, wheel_source=None, meshlet_revision=None, components=None, steering_expected=False, package_levels=None, render_joints=None, damage=None, articulation=None, glass_streams=False, light_circuit=None, insert_cache=None):
    from panels import JOINTS, alignment, mapping, read_groups, section_owners
    from position_buffer import position_bounds
    from reference_fragment import FragmentView
    check(raw[:8]==b"RSC8\x62\x1f\0\0","Unsupported fragment header")
    size,gpu=(x&~15 for x in struct.unpack_from("<II",raw,8))
    check(size+gpu+16==len(raw),"Truncated fragment")
    v=memoryview(raw)[16:16+size]
    p=memoryview(raw)[16+size:]
    def word(at,fmt="H"):
        return struct.unpack_from("<"+fmt,v,at)[0]
    def ptr(at,length):
        start=word(at,"Q")-0x50000000
        check(0<=start<=size-length,f"Missing or invalid resource link at {at:#x}")
        return start
    draw=ptr(24,112)
    sk=ptr(draw+24,112)
    count=word(sk+108)
    check(count>0,"Missing primary skeleton")
    bones=ptr(sk+40,count*80)
    pose=[np.frombuffer(v,"<f4",count*16,ptr(sk+field,count*64)).reshape(count,4,4)[:,:,:3]
          for field in (56,48)]
    layout=[]
    for i in range(count):
        a=bones+80*i
        name=bytes(v[ptr(a+48,1):][:128]).split(b"\0")[0].decode("ascii")
        check(word(a+72)==i and word(a+76)==i,f"Invalid joint reference for {name}")
        layout.append((name,word(a+70),word(a+74)))
    electrical = layout
    if light_circuit is not None:
        from light_circuits import check_contacts
        layout=check_contacts(light_circuit,layout,v,sk,ptr)
    # A valid inverse bind can coexist with a stale descriptor after retargeting.
    # Compare local XYZ only. The fourth lane contains native metadata.
    translations = np.ndarray((count, 3), dtype="<f4", buffer=v, offset=bones+16, strides=(80, 4))
    matches = np.isclose(translations, pose[0][:, 3, :], rtol=0, atol=3e-6).all(axis=1)
    if not matches.all():
        joint = int(np.flatnonzero(~matches)[0])
        raise ValueError(f"Descriptor and local bind translation disagree for {layout[joint][0]} (joint {joint})")
    world=verify_pose([row[1] for row in layout],*pose)
    carriers=None
    original=None
    if native_tier is not None and wheel_source in {"native","imported"}:
        from donor_profiles import pinned_reference
        from reference_data import reference
        from wheel_kinematics import verify_kinematics
        _,verified=reference(donor+native_tier+".zft")
        pinned_reference(donor,native_tier,verified)
        original=verified["drawable"]["skeleton"]
        check([(b["name"],b["parent"]) for b in original]==
              [(n,p if i else None) for i,(n,p,_) in enumerate(layout)],
              "Native mechanical hierarchy does not match the selected reference")
        if wheel_source=="imported":
            from wheel_assembly import brake_carriers, rolling_joints
            check(components is not None and render_joints==rolling_joints(b["name"] for b in original),
                  "Invalid wheel rendering joints for this donor")
            carriers=brake_carriers(original)
        verify_kinematics(FragmentView(v,p),verified,None,exact_retained=wheel_source=="native",
                          imported_components=components if wheel_source=="imported" else None)
    else:
        missing=REQUIRED-{row[0] for row in layout}
        check(not missing,"Missing mechanical or occupant joints "+", ".join(sorted(missing)))
        if wheel_source is not None or package_levels is not None:
            check_axle_links(layout,world,render_joints)
    if panel_sections is not None or articulation is not None:
        skeleton=[dict(index=i,name=name,parent=parent if i else None,pivot=world[i,3,:3])
                  for i,(name,parent,_) in enumerate(layout)]
        if articulation is not None:
            from articulation import verify_links, window_links
            view=FragmentView(v,p)
            links=verify_links(skeleton,read_groups(view,skeleton),articulation,bind=original)
            glass=window_links(view,skeleton)
            if glass_streams>=4:
                from physics_pose import verify_child_frames
                verify_child_frames(view,skeleton,world)
        else:
            links=mapping(skeleton,read_groups(FragmentView(v,p),skeleton),donor)
    if package_levels is not None:
        from collision_fit import read_envelope
        package_levels.append(read_envelope(FragmentView(v,p)))
    roles=JOINTS if articulation is None else articulation
    visual=set(JOINTS.values())
    if articulation is not None:
        from articulation import DOORS,BUMPERS
        visual.update(articulation.values())
        visual.update(DOORS.values())
        visual.update(BUMPERS.values())
    windows=read_windows(v)
    pane_slots={geometry_slot(record):record for record in windows.values()} if articulation is not None else {}
    if articulation is not None:
        if glass_streams>=5:
            from quarter_glass import readback
            glass=readback(view,skeleton,windows,glass,donor,insert_cache if insert_cache is not None else {})
        check(len(pane_slots)==len(windows), "Multiple glass children claim one surface")
    check(not windows or word(draw+80,"Q"),"Missing first drawable level for breakable glass")
    retained=None
    if fixed_tier is not None:
        from donor_deformation import fixed_bindings, records
        from donor_profiles import pinned_reference
        from reference_data import reference
        from reference_fragment import ReferenceFragment
        path, ref = reference(donor+fixed_tier+".zft")
        pinned_reference(donor,fixed_tier,ref)
        stock, stock_bones = ReferenceFragment(path), ref["drawable"]["skeleton"]
        check([b["name"] for b in stock_bones]==[name for name,_,_ in layout],
              "Fixed-body skeleton does not match the donor")
    if retained_tier is not None:
        from donor_sections import check_reference, check_mask, WINDOWS
        from donor_deformation import bindings, records
        check(panel_sections is not None,"Missing retained panel declarations")
        first,retained,stock,stock_bones=check_reference(FragmentView(v,p),donor,retained_tier,windows)
        check([b["name"] for b in stock_bones]==[name for name,_,_ in layout],
              "Retained skeleton does not match the donor")
    levels=0
    owners={}
    for lod,field in enumerate(range(draw+80,draw+112,8)):
        if not word(field,"Q"):continue
        levels+=1
        level=ptr(field,16)
        check(word(level+8)==word(level+10)==1,"Unexpected drawable model count")
        m=ptr(ptr(level,8),64)
        n=word(m+16)
        check(n and n==word(m+18)==word(m+54),"Inconsistent geometry and material slot counts")
        table=ptr(m+8,n*8)
        materials=ptr(m+32,2*n)
        from native_palette import MASK_STRIDE, validate_section_masks
        mask=ptr(m+40,MASK_STRIDE*n)
        check(mask+n*MASK_STRIDE<=table,"Section masks overlap the geometry table. Recompile this legacy package")
        expected=section_owners(panel_sections,n,roles) if panel_sections is not None else {}
        boxes={}
        if expected:
            bounds=ptr(m+24,32*(n+1))
        if retained:
            check(first+len(retained[lod])==n and not any(j>=first for j in expected),"Unexpected retained section range")
            if damage is None:
                samples=bindings(stock,lod,donor,stock_bones)
        elif fixed_tier is not None and damage is None:
            samples=fixed_bindings(stock,lod,donor,stock_bones)
        joints=[]
        wheel_roots=set()
        strict_wheels=wheel_source=="imported" if wheel_source is not None else None
        for j in range(n):
            g=ptr(table+8*j,80)
            check(word(g+44)==count,"Geometry palette does not match the primary skeleton")
            if retained:
                vb,decl=claim_buffers(owners,lod,j,g,ptr)
            else:
                vb=ptr(g+8,80)
                decl=ptr(vb+64,320)
            length=4*word(vb+8,"I")
            offset=word(vb+24,"Q")-0x60000000
            check(0<=offset<=gpu-length and length>=128,"Invalid vertex allocation")
            start=(struct.unpack_from("<I",p,offset+32)[0]>>8)*2
            widths=[v[decl+208+i] for i in range(52) if word(decl+4*i,"I")==start and v[decl+208+i]]
            check(widths in ([1],[2]),"Invalid rigid bone channel")
            width=widths[0]
            vertices=word(decl+312,"Q")>>10
            check(vertices and 128<=start<=length-vertices*width,"Truncated joint stream")
            ids=np.frombuffer(p,"<u"+str(width),vertices,offset+start)
            if retained and j>=first:
                address,material,box,expected_mask=retained[lod][j-first]
                check(g+0x50000000==address and word(materials+2*j)==material,
                      "Wrong retained geometry or material")
                actual=bytes(v[mask+j*MASK_STRIDE:mask+(j+1)*MASK_STRIDE])
                check(actual==expected_mask,"Retained mask changed")
                check_mask(ids,actual,count)
                if j==first:
                    check({layout[i][0] for i in np.unique(ids)}==set(WINDOWS[donor].values()),
                          "Wrong donor glass joints")
                continue
            bone=int(ids[0])
            check(bone<count and (ids==bone).all(),f"Section {j} has an invalid rigid joint")
            # A package predating the revision marker can still contain wide
            # glass, light or panel joints. Test the actual buffers for both.
            if meshlet_revision is not None or wheel_source is not None or width == 2 or (glass_streams>=4 and j in pane_slots):
                holder=ptr(g+64,16)
                ib=ptr(holder,64)
                index_start=word(ib+24,"Q")-0x60000000
                index_length=4*word(ib+8,"I")
                check(0<=index_start<=gpu-index_length,"Invalid meshlet index allocation")
                check_meshlet_joints(p[index_start:index_start+index_length],p[offset:offset+length],
                                      width,vertices,bone)
            if j in pane_slots:
                from position_buffer import decode_positions
                from vehicle_glass import verify_glass_fit
                surface=decode_positions(p,offset,length,vertices)
                verify_glass_fit(pane_slots[j],surface)
                if glass_streams>=4:
                    from glass_fracture import verify
                    from meshlet_buffer import decode_triangles
                    triangles=decode_triangles(p[index_start:index_start+index_length],vertices)
                    verify(pane_slots[j],surface,triangles,revision=glass_streams)
            if glass_streams and (j in pane_slots or
                    (glass_streams>=2 and is_glass(v,ptr(draw+16,26),word(materials+2*j)))):
                fixed = (glass_streams>=2 and articulation is not None
                         and layout[bone][0] not in glass.values())
                read_attributes(v,p,decl,offset,length,vertices,fixed=fixed)
            joints.append(bone)
            role=expected.get(j)
            name=layout[bone][0]
            if name == "steeringwheel" and steering_expected:
                from donor_deformation import records
                values=records(v,p,decl,offset,length,vertices)
                check(np.all((values & 0xffff)==(0x8000|bone)),
                      f"Wrong steering deformation owner at LOD {lod}, section {j}")
                if damage is None and (retained or fixed_tier is not None) and bone not in samples:
                    from donor_deformation import steering_binding
                    samples.update(steering_binding(stock,lod,donor,stock_bones))
            if name in WHEEL_SECTIONS:
                # Earlier packages used joint-only masks. Require consistent
                # masks and native owners for the new format and every new build.
                if strict_wheels is None:
                    strict_wheels=bool(v[mask+j*MASK_STRIDE]&1)
                if strict_wheels:
                    from donor_deformation import records
                    wheel_roots.add(bone)
                    check(v[decl+228]==width and word(decl+80,"I")==start,
                          f"Invalid {name} joint declaration")
                    check_wheel_owner(bone,width,v[decl+280],records(v,p,decl,offset,length,vertices))
            if role:
                check(name==roles[role],f"LOD {lod} section {j} for {role} uses {name}, expected {roles[role]}")
                check(v[decl+228]==width and word(decl+80,"I")==start,
                      f"Invalid {role} joint stream in section {j}")
                box=position_bounds(p,offset,length,vertices)
                stored=np.frombuffer(v,"<f4",8,bounds+32*(j+1)).reshape(2,4)[:,:3]
                check(np.allclose(stored,box,rtol=0,atol=1e-5),f"Inconsistent bounds for {role} section {j}")
                boxes.setdefault(role,[]).append(box)
            else:
                check(name not in visual,f"Undeclared panel joint {name} in section {j}")
            # Wheel records come from the base tier even when the donor's
            # high LOD contributes retained window sections.
            if damage is not None:
                from donor_deformation import records
                from position_buffer import decode_positions
                damage.verify(layout,bone,decode_positions(p,offset,length,vertices),
                              records(v,p,decl,offset,length,vertices))
            elif (retained and bone not in wheel_roots) or fixed_tier is not None:
                values=records(v,p,decl,offset,length,vertices)
                check(bone in samples and np.isin(values,samples[bone][1]).all(),
                      f"Wrong deformation binding for {name} in section {j} at LOD {lod}")
        if steering_expected:
            check(any(layout[j][0]=="steeringwheel" for j in joints),
                  f"Missing animated steering geometry at LOD {lod}")
        if wheel_source is not None:
            check_wheel_sections((layout[j][0] for j in joints),wheel_source,components,render_joints,carriers)
        if light_circuit and "sharedLensSet" in light_circuit:
            import headlamp_lenses
            headlamp_lenses.verify(layout,world,damage,joints)
        if lamp_levels is not None:
            from vehicle_lighting import check_lamp_sections
            lamp_levels.append(check_lamp_sections(v,ptr(draw+16,26),materials,joints,electrical))
        validate_section_masks(v[mask:mask+len(joints)*MASK_STRIDE],joints,count,v[m+49],
                               include_root=retained is not None,root_joints=wheel_roots)
        for role,parts in boxes.items():
            alignment(role,links[roles[role]]["pivot"],parts)
        if windows and not retained:
            check_windows(v,ptr(draw+16,26),windows,materials,joints,layout,
                          glass if articulation is not None else WINDOW_BONES)
    check(levels,"No active drawable LOD")
    return layout,pose


def check_handling(path,model):
    import json
    from handling_info import validate_binding,inspect_private
    manifest=json.loads((path/"package.json").read_text(encoding="utf-8-sig"))
    check(not {"wheelSpinRevision", "wheelVisualRevision"}.intersection(manifest),
          "Obsolete experimental wheel joint rotation. Recompile from the editable project.")
    from donor_profiles import package_profile
    donor=package_profile(manifest)
    private=manifest.get("privateHandlingInfo",False)
    import handling_catalog
    from drive_profiles import choice as select_drive
    from engine_audio import choice as select_audio
    select_audio(manifest,manifest=True,verify=True)
    drive=select_drive(manifest,donor,manifest=True)
    handling_catalog.validate(manifest.get("handlingOverrides",{}),private,donor=drive)
    resource=path/(model+"_handlinginfo.zmt")
    if type(private) is not bool or resource.is_file()!=private or (resource.name in manifest["files"])!=private:
        raise ValueError("Handling mode and local resource disagree for "+model)
    validate_binding((path/"startup.body").read_bytes(),model,private)
    if donor!="phoenix":
        from startup_family import validate_body_spawn
        validate_body_spawn((path/"startup.body").read_bytes(),model,donor)
    if private:
        from handling_info import owner_id
        if "handlingOwner" in manifest and manifest["handlingOwner"]!=f"{owner_id(model):016x}":
            raise ValueError("Wrong handling owner for "+model)
        inspect_private(resource.read_bytes(),model,drive,allow_legacy="handlingOwner" not in manifest)
        if manifest.get("handlingRevision")==2:
            from handling_info import validate_presets
            validate_presets((path/"startup.body").read_bytes(),model)
        elif "handlingRevision" in manifest or "handlingOverrides" in manifest:
            raise ValueError("Unsupported private handling revision")
    return manifest


def check_package(path,model,*,wheel_source=None):
    manifest=check_handling(path,model) if (path/"package.json").is_file() else {}
    import plate_carrier
    source_plate=plate_carrier.requested(manifest)
    if source_plate:
        plate_carrier.verify_package((path/"startup.body").read_bytes(),model,manifest["donor"])
    names=[model+suffix+".zft" for suffix in ("","_mid","_hi")]
    components=None
    if "importedWheelAssembly" in manifest:
        from wheel_assembly import validate_components
        components=validate_components(manifest["importedWheelAssembly"])
        check(wheel_source in (None,"imported"),"Conflicting imported wheel assembly")
        wheel_source="imported"
    render_joints=manifest.get("wheelRenderJoints")
    if "wheelRenderJoints" in manifest:
        check(components is not None and isinstance(render_joints,dict),
              "Visual wheel joints require an imported assembly")
    from vehicle_fit import wheel_catalog_flags
    catalogue_tyres=None
    if any(wheel_catalog_flags(manifest)):
        from startup_component import verify_wheel_catalog
        if components is None:
            check(wheel_source in (None,"native"),"Conflicting donor wheel mode")
            wheel_source="native"
        records=verify_wheel_catalog((path/"startup.body").read_bytes(),model)
        if components is None or "tyres" not in components:
            from wheel_fit import dimensions
            catalogue_tyres=dimensions(records)
    revision=manifest.get("meshletJointRevision")
    check(revision is None or (type(revision) is int and revision == 1),"Unsupported meshlet joint encoding")
    damage=None
    if "deformationRevision" in manifest:
        from deformation_lattice import DamageCheck,Lattice
        from reference_fragment import ReferenceFragment
        version=manifest["deformationRevision"]
        check(type(version) is int and version==1,"Unknown deformation binding revision")
        damage=DamageCheck(Lattice.read(ReferenceFragment(path/names[0])))
    panels=manifest.get("panelSections",{})
    if "panelSections" in manifest:
        check(isinstance(panels,dict) and panels.keys()==set(names)
              and all(isinstance(row,dict) and row for row in panels.values()),
              "Expected panel assignments for all three tiers")
        check(all(row.keys()==panels[names[0]].keys() for row in panels.values()),
              "Inconsistent panel roles across tiers")
    articulation=None
    glass_streams=False
    if "nativeArticulation" in manifest:
        rig=manifest["nativeArticulation"]
        check(damage is not None and not manifest.get("retainDonorWindows") and isinstance(rig,dict)
              and type(rig.get("version")) is int and rig["version"]==1 and isinstance(rig.get("panels"),dict)
              and rig["panels"].keys()==panels.get(names[0],{}).keys(),"Inconsistent native component manifest")
        articulation=rig["panels"]
        if "glassStreams" in rig:
            glass_streams=rig["glassStreams"]
            check(type(glass_streams) is int and 1 <= glass_streams <= STREAM_REVISION,
                  "Unsupported native pane streams")
    reference=None
    lamp_levels=[]
    from donor_profiles import FIXED_PROFILES, PINS
    measured=manifest.get("donor","phoenix") not in PINS
    if measured:
        from donor_profiles import package_profile
        from reference_data import ensure_donor
        selected=package_profile(manifest)
        check(wheel_source in ("native","imported"), "Missing selected donor wheel source")
        ensure_donor(selected)
    package_levels=[] if "donor" in manifest else None
    insert_cache={}
    for name in names:
        try:
            layout,pose=inspect_fragment((path/name).read_bytes(),panel_sections=panels.get(name),lamp_levels=lamp_levels,wheel_source=wheel_source,
                donor=manifest.get("donor","phoenix"),meshlet_revision=revision or 0,components=components,
                steering_expected=manifest.get("steeringBound",False), package_levels=package_levels,
                render_joints=render_joints,damage=damage,articulation=articulation,glass_streams=glass_streams,
                light_circuit=manifest.get("nativeLightCircuit"),insert_cache=insert_cache,
                native_tier=name[len(model):-4] if measured else None,
                fixed_tier=name[len(model):-4] if manifest.get("donor") in FIXED_PROFILES else None,
                retained_tier=name[len(model):-4] if manifest.get("retainDonorWindows") else None)
            check(all(level==lamp_levels[0] for level in lamp_levels),
                  "Inconsistent lamp joints across native LODs")
            if source_plate:
                check(plate_carrier.rear_mount(layout) is not None,"Invalid source plate mounting")
            if reference is None:
                reference=layout,pose
            else:
                check(layout==reference[0] and all(np.array_equal(a,b) for a,b in zip(pose,reference[1])),
                      "Inconsistent skeleton or bind transforms across LODs")
        except (ValueError,struct.error,IndexError) as exc:
            raise ValueError(f"{name} — {exc}. Rebuild all three LODs from the same native profile.") from exc
    if package_levels is not None:
        from collision_fit import compare_levels, include_catalogue_tyres
        if catalogue_tyres:
            layout,pose=reference
            world=verify_pose([row[1] for row in layout],*pose)
            centres={name:matrix[3,:3] for (name,_,_),matrix in zip(layout,world)}
            package_levels=[include_catalogue_tyres(level,catalogue_tyres,centres)
                            for level in package_levels]
        return dict(zip(names, compare_levels(package_levels)))
