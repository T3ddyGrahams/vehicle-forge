"""Independent front indicators on free, rigid optical leaves.

A combined daytime/turn command is only divisible when the import supplies
both complete functions on each side. The original controller must also
have an unused, paired turn step and compatible stock optical records.
"""
import numpy as np


# The primary sockets are absent. Use the first numbered slot in each
# native turn command, never an unused name outside that command.
CONTACTS = {"indicator_"+s+"f1": "headlight_"+s+"_glass" for s in "lr"}


def housing(layout):
    """Only symmetric fixed cases with separate low, high and daytime joints."""
    by = {v[0]:i for i,v in enumerate(layout)}
    if (len(by)!=len(layout) or any(n.startswith(("indicator_lf","indicator_rf")) for n in by)
            or "chassis" not in by):
        return False
    for side in "lr":
        case = "headlightcase_"+side+"f"
        high, low = "headlight_hi_"+side, "headlight_"+side
        leaf, day = low+"_glass", "drlight_"+side+"f"
        expected = {case:"chassis", low:case, high:case, day:case, leaf:high}
        if (any(n not in by or layout[by[n]][1]!=by[parent] for n,parent in expected.items())
                or any(item[1] in (by[leaf],by[day]) for item in layout)):
            return False
    return True


def _sources(doc,cfg,rows,candidates,regions,anchors,rig,slots):
    """Require one whole, unedited fixed source for each independent function."""
    from signal_lamps import eligible
    from vehicle_lighting import joint_name
    from source_lamps import gta5_lighting
    gta = gta5_lighting(doc)
    expected = {base+s+end:channel+i for i,s in enumerate("lr")
                for base,end,channel in (("indicator_","f",5),("drlight_","f",14),("headlight_","",1))}
    found, claimed = {},set()
    for key,lamp in candidates.items():
        name = joint_name(lamp)
        if name not in expected:
            continue
        node,i,_ = map(int,key.split(":"))
        mesh = doc["meshes"][doc["nodes"][node]["mesh"]]
        source = node,mesh.get("_source_primitives",range(len(mesh["primitives"])))[i]
        prim = mesh["primitives"][i]
        ids = regions.get(key,())
        if (name in found or source in claimed or not len(ids) or lamp.get("explicit")
                or lamp.get("confidence")!="high" or lamp.get("pairedIndicator") or lamp.get("pairedDaytime")
                or source in rig.fixed_glass or source in rig.panes or source in rig.static_vertices
                or rig.joints.get(rig.selected.get(source),"chassis")!="chassis"
                or prim.get("material")!=lamp["material"]
                or len(ids)!=doc["accessors"][prim["attributes"]["POSITION"]]["count"]
                or name.startswith("indicator_") and slots.get((node,i))):
            return {}
        bound = anchors.get((node,i),{})
        channel, valid = eligible(lamp,rows,prim,gta,cfg.get("material_overrides") or {},bound.get(ids[0]))
        if (not valid or gta and channel!=expected[name] or set(bound.values())-{name}):
            return {}
        point = np.asarray(lamp["position"],dtype=float)
        if point.shape!=(3,) or not np.isfinite(point).all():
            return {}
        found[name] = key,point
        claimed.add(source)
    return found if found.keys()==expected.keys() else {}


def _free(fragment,bones,damage,rig):
    """Reject glass hardware, moving lamps and any previously claimed leaf."""
    from deformation_lattice import RIGID
    from panels import read_groups
    from vehicle_glass import read_windows
    grid = damage.grid
    if len(bones)!=len(grid.bones) or not housing([(b["name"],b["parent"]) for b in bones]):
        return False
    by = {b["name"]:b for b in bones}
    groups = read_groups(fragment,bones)
    windows = read_windows(fragment.v)
    for side in "lr":
        case = groups.get("headlightcase_"+side+"f",{})
        low = "headlight_"+side
        if case.get("parent")!="chassis" or any(k in windows for k in case.get("children",())):
            return False
        for n in (low+"_glass","drlight_"+side+"f"):
            b = by[n]
            i = b["index"]
            if (n in groups or n in rig.positions or n in rig.targets or n in rig.joints.values()
                    or n in damage.fixed_without_base.values() or n in damage.roof_contacts
                    or any(joint==n for _,joint in damage.windows)
                    or damage.regions.get(i)!=RIGID+i or np.any(grid.blocks[:,6]==i)
                    or tuple(grid.bones[i,:5])!=(512,b["parent"],65535,65535,65535)):
                return False
        lens = np.asarray(by[low+"_glass"]["bind_matrix"]).reshape(4,4)[:3,:3]
        for n in (low,"headlight_hi_"+side):
            axis = np.asarray(by[n]["bind_matrix"]).reshape(4,4)[:3,:3]
            if not np.allclose(lens,axis,atol=1.e-5,rtol=0):
                return False
    return True


def plan(doc,cfg,rows,candidates,regions,anchors,rig,damage,skeleton,slots,*,archive=None):
    """Prove the source, typed electrical assembly and all tiers before assignment."""
    donor = cfg.get("donor")
    if (not donor or rig is None or damage is None or cfg.get("retain_donor_windows")
            or cfg.get("import_mode")=="manual" or (cfg.get("lighting") or {}).get("changes")
            or any(cfg.get(k) for k in ("light_positions","headlamp_aim","inactive_lamp_edits"))
            or not housing([(b["name"],b.get("parent")) for b in skeleton])):
        return {}
    sources = _sources(doc,cfg,rows,candidates,regions,anchors,rig,slots)
    if not sources:
        return {}
    from complex_drawable import scene_instances
    from light_circuits import catalogue, front_pair, resolve_installed
    from mirror_contacts import _insertions, _references
    result = {}
    try:
        index = catalogue(archive)
        if not front_pair(index,resolve_installed(index,donor,archive)):
            return {}
        for fragment,ref in _references(donor,archive):
            bones = ref["drawable"]["skeleton"]
            if (not _free(fragment,bones,damage,rig) or not _insertions(fragment,bones,CONTACTS)):
                return {}
            placement = np.asarray(scene_instances(doc,cfg,ref,placement_only=True))
            points = {}
            for name,(_,xyz) in sources.items():
                x,z,y,_ = placement@np.r_[xyz,1.]
                points[name] = np.array([x,-y,z])
            span = np.linalg.norm(points["headlight_l"]-points["headlight_r"])
            for side,sign in (("l",-1),("r",1)):
                main = points["headlight_"+side]
                name = "indicator_"+side+"f"
                tag = name+"1"
                key = sources[name][0]
                lamp = points[name]
                day = points["drlight_"+side+"f"]
                if (any(not np.isfinite(x).all() or x[0]*sign<=0 or x[1]<=0 for x in (main,lamp,day))
                        or np.linalg.norm(lamp-main)>span/3
                        or key in result and not np.allclose(lamp,result[key]["contactPosition"],atol=3e-6,rtol=0)):
                    return {}
                result[key] = dict(joint=CONTACTS[tag],contact=tag,contactPosition=lamp.tolist(),
                                   contactOffset=[0.,0.,0.])
    except (OSError,ValueError,KeyError):
        return {}
    return result
