"""Display shared wheel drawables on verified empty mounts in the source view only."""
from collections import defaultdict

import numpy as np

from hub_recovery import CORNERS, circular, joint_hubs, wheel_clusters
from wheel_assembly import assembly_node, classify
from wheel_instancing import donor_of, repeat_scale


def _instances(parts, keys, templates, hubs, occupied, rotors, calipers):
    for dst in CORNERS:
        if dst in occupied:
            continue
        src = donor_of(dst,templates,occupied)
        if not src:
            continue
        a, b = hubs[src], hubs[dst]
        radial = b["radius"]/a["radius"]
        width = b["width"]/a["width"]
        side = 1 if dst[0]==src[0] else -1
        for index in templates[src]:
            mesh, material, v, n, ix = parts[index]
            delta = v - a["center"]
            role = classify("wheel",delta,a["radius"],calipers=calipers[src])
            if "brakediscs" in role and dst in rotors:
                continue
            # The wheel box measures tread width, not brake disc thickness.
            scale = repeat_scale(side,radial if "brakediscs" in role else width,radial)
            pos = (delta*scale + b["center"]).astype("f")
            normal = (n/scale).astype("f")
            attrs, basis = parts.source[index]
            parts.source.append((attrs,scale[:,None]*basis))
            parts.wheels.append(dst)
            parts.wheel_instances[dst] = src
            parts.append((mesh,material,pos,normal,ix))
            # Editing a shared surface must still find its real primitive.
            keys.append(keys[index])


def complete(doc, matrices, parts, keys, low, high):
    """Reuse a real, circular wheel. Never promote a preview to an import binding."""
    from fit_scene import scene_markers
    nodes = doc["nodes"]
    markers = scene_markers(doc,matrices,low,high)
    if not all("wheel_"+k in markers for k in CORNERS):
        return
    by_node = defaultdict(list)
    for index,(i,_) in enumerate(keys):
        by_node[i].append(index)
    templates, measured, occupied = {}, {}, set()
    for k in CORNERS:
        i, centre = markers["wheel_"+k]
        node = nodes[i]
        if "mesh" not in node:
            if node.get("children"):
                occupied.add(k)
            continue
        occupied.add(k)
        if not by_node[i]:
            continue
        hit = circular(np.concatenate([parts[j][2] for j in by_node[i]]),low,high)
        if not hit or hit[0]!=k or np.linalg.norm(hit[1]-centre)>.2*hit[2]:
            continue
        templates[k] = by_node[i]
        # With recorded wheel boxes, use the ratio of like measurements on both axles.
        if node.get("extras",{}).get("discDimensions") is None:
            measured[k] = dict(center=centre,radius=hit[2],width=hit[3])
    if not templates or len(occupied)==4:
        return
    hubs = joint_hubs(measured,markers,nodes,matrices,low,high)
    if not hubs:
        return
    rotors, calipers = set(), defaultdict(list)
    for index,(i,_) in enumerate(keys):
        v = parts[index][2]
        joint = assembly_node(nodes[i].get("name"),parts.wheels[index])
        if not joint or joint[0] not in hubs:
            # Separate or merged wheels may fill nominally empty sockets.
            if len(v)>=12 and v[:,1].min()<=low[1]+.1*(high[1]-low[1]):
                for cluster in wheel_clusters(v,low,high):
                    hit = circular(cluster,low,high)
                    if hit:
                        occupied.add(hit[0])
            continue
        k, owner = joint
        local = v - hubs[k]["center"]
        role = classify(owner,local,hubs[k]["radius"])
        if role & {"tyres","rims"}:
            occupied.add(k)
        elif "brakediscs" in role:
            rotors.add(k)
        else:
            radius = np.linalg.norm(local[:,1:],axis=1)
            calipers[k].append((local[:,0].min(),local[:,0].max(),radius.min(),radius.max()))
    _instances(parts,keys,templates,hubs,occupied,rotors,calipers)
