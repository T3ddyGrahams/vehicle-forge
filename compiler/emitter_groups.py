"""Source-space projection for one optic split into several draw calls."""
from collections import defaultdict

import numpy as np


def _carriers(doc, cfg, nodes):
    """Prove a common frame for rigid sibling draw calls only.

    The parent can itself move. Its unanimated, unbound leaf meshes then
    travel together. Scene roots, separately attached parts, skins and
    morph targets cannot establish that relationship from a rest pose.
    """
    from articulation import role_name
    from component_hints import exported
    from emitter_layout import JOINTS, OPTIONAL, _source_name

    fixed = {}
    if len(nodes) < 2:
        return fixed

    bound = {i for skin in doc.get("skins", ()) for i in skin.get("joints", ())}
    bound.update(skin.get("skeleton") for skin in doc.get("skins", ()))
    bound.update(c.get("target", {}).get("node")
                 for a in doc.get("animations", ()) for c in a.get("channels", ()))
    bound.update(doc["scenes"][doc.get("scene",0)]["nodes"])
    control = cfg.get("articulation") or {}
    parts = {s for k in ("parts", "colliders") for s in control.get(k, {}).values() if s}

    for parent, obj in enumerate(doc["nodes"]):
        for i in obj.get("children", ()):
            if i not in nodes or i in bound:
                continue
            if i in fixed:
                # A mesh instance reached via two hierarchy paths is ambiguous.
                del fixed[i]
                bound.add(i)
                continue
            node = doc["nodes"][i]
            name = node.get("name", "")
            meta = node.get("extras") or {}
            if ("mesh" not in node or node.get("children") or node.get("extensions")
                    or "skin" in node or "weights" in node or not isinstance(meta, dict)
                    or any(k in meta for k in ("sourceJoint", "pivot", "bindMatrix"))
                    or name in parts or role_name(name) or exported(name)
                    or _source_name(node) in JOINTS or _source_name(node) in OPTIONAL):
                continue
            mesh = doc["meshes"][node["mesh"]]
            if ("weights" in mesh or any(p.get("targets") or "JOINTS_0" in p["attributes"]
                                         for p in mesh["primitives"])):
                continue
            fixed[i] = parent
    return fixed


def candidates(lamps, cfg, doc):
    """Collect optical samples on one source node or a proven rigid carrier."""
    if cfg.get("import_mode") == "manual":
        return {}
    edits = (cfg.get("lighting") or {}).get("changes", {})
    groups = defaultdict(list)
    carriers = _carriers(doc, cfg, {int(key.partition(":")[0]) for key in lamps})
    for key, lamp in lamps.items():
        pair = key.rsplit(":",1)[0]
        if (lamp.get("explicit") or lamp.get("unresolved")
                or lamp.get("side") not in ("left","right")
                or lamp.get("role") not in ("indicator","reverse","low","high","daytime","brake","tail")
                or lamp.get("material",-1) < 0 or key in edits or pair in edits
                or any(key in cfg.get(field,{}) for field in
                       ("light_positions","headlamp_aim","inactive_lamp_edits"))):
            continue
        node = int(pair.partition(":")[0])
        frame = ("parent",carriers[node]) if node in carriers else ("node",node)
        identity = (frame, lamp["material"], lamp["side"],
                    lamp["role"], lamp.get("sourceChannel"), lamp.get("yaw"))
        groups[identity].append(key)
    return {k:group for group in groups.values() if len(group)>1 for k in group}


def _joined(vertices, ids):
    """Follow seams shared by two faces spanning opposite sides of an edge."""
    links = defaultdict(set)
    edges = {}
    for i, faces in enumerate(ids):
        for a, b, c in faces.tolist():
            for x, y, tip in ((a,b,c), (b,c,a), (c,a,b)):
                if x == y:
                    continue
                edge = (x,y) if x < y else (y,x)
                if edge not in edges:
                    edges[edge] = (i,tip)
                    continue
                first = edges[edge]
                if first is None:
                    # Three faces do not define a unique seam.
                    return False
                edges[edge] = None
                j, other = first
                if i == j:
                    continue
                # Winding can differ across draw calls. Compare the incident
                # half-planes, rejecting coincident decals and folded copies.
                start = vertices[x]
                v = vertices[y] - start
                p = vertices[tip] - start
                q = vertices[other] - start
                if (p @ q) * (v @ v) >= (p @ v) * (q @ v):
                    return False
                links[i].add(j)
                links[j].add(i)
    reached = {0}
    pending = [0]
    while pending:
        for i in links[pending.pop()]-reached:
            reached.add(i)
            pending.append(i)
    return len(reached)==len(ids)


def _same_faces(template, translated, tol):
    """Compare triangle multisets in a common, translation-free frame.

    Rank nearly equal coordinates together before sorting. Comparing raw
    floats lexicographically fails at a vertical edge when translation
    round-off changes which corner sorts first. Check each resulting
    spatial cluster's actual span, so a chain of near neighbours cannot
    bridge a real gap. Retain every corner, diagonal and multiplicity.
    """
    if np.max(abs(template-translated)) <= tol:
        return True
    pts = np.concatenate((template, translated)).reshape(-1,3)
    ranks = np.empty(pts.shape, dtype=np.intp)
    for axis, values in enumerate(pts.T):
        order = np.argsort(values)
        ranks[order,axis] = np.cumsum(np.diff(values[order], prepend=-np.inf) > tol)
    _, ids = np.unique(ranks, axis=0, return_inverse=True)
    ids = ids.ravel()
    order = np.argsort(ids)
    starts = np.flatnonzero(np.diff(ids[order], prepend=-1))
    ordered = pts[order]
    if np.any(np.maximum.reduceat(ordered,starts) - np.minimum.reduceat(ordered,starts) > tol):
        return False

    a, b = np.sort(ids.reshape(2,-1,3), axis=2)
    return np.array_equal(a[np.lexsort(a.T)], b[np.lexsort(b.T)])


def _repeated(parts, centres, tol):
    """A compact straight array of identical, translated LED chips.

    Disconnected housings cannot be joined merely because their names
    and materials match. Require the complete triangle pattern at equal
    pitch, local to the size of the light chips themselves.
    """
    template = parts[0]
    if any(v.shape!=template.shape for v in parts):
        return False
    axis = np.ptp(centres,axis=0).argmax()
    ordered = centres[np.argsort(centres[:,axis])]
    steps = np.diff(ordered,axis=0)
    pitch = np.linalg.norm(steps[0])
    size = np.linalg.norm(np.ptp(template.reshape(-1,3),axis=0))
    if (pitch <= tol or pitch > 4*size or np.max(abs(steps-steps[0])) > tol):
        return False
    if np.ptp(template.reshape(-1,3) @ (steps[0]/pitch)) > pitch + tol:
        return False
    local = template-centres[0]
    return all(_same_faces(local, v-c, tol) for v,c in zip(parts[1:],centres[1:]))


def _fit(samples):
    triangles,weights,centres = zip(*samples)
    centres = np.asarray(centres)
    points = np.concatenate(triangles).reshape(-1,3)
    if not len(points) or not np.isfinite(points).all():
        return None
    tol = 8*np.finfo(np.float32).eps*max(np.ptp(points,axis=0).max(), abs(points).max())
    vertices,idx = np.unique(points,axis=0,return_inverse=True)
    split = np.cumsum([len(p) for p in triangles[:-1]])
    groups = np.split(idx.reshape(-1,3),split)
    joined = _joined(vertices,groups)
    if not joined:
        if not _repeated(triangles,centres,tol):
            return None
        # Reject parallel copies on different depth planes.
        a,b,c = triangles[0][0]
        normal = np.cross(b-a,c-a)
        if np.max(abs((vertices-a)@normal)) > tol*np.linalg.norm(normal):
            return None
    return tuple(np.average(centres,axis=0,weights=weights).tolist()), joined


def mark(lamps, groups, samples):
    """Keep triangle evidence local. Only the centre and source keys survive."""
    def record(keys, field):
        if len(keys) < 2 or not all(k in samples for k in keys):
            return
        fit = _fit([samples[k] for k in keys])
        if fit is not None:
            assembly = (tuple(sorted(keys)), *fit)
            for k in keys:
                lamps[k][field] = assembly

    for name, keys in groups.items():
        if name != keys[0]:
            continue
        record(keys, "projectionAssembly")
        by_node = defaultdict(list)
        for key in keys:
            by_node[key.partition(":")[0]].append(key)
        if len(by_node) > 1:
            # Siblings may later resolve to different electrical sockets.
            # Preserve the original single-node proof in that case.
            for subset in by_node.values():
                record(subset, "projectionLocal")


def projection(keys, lamps, switches, *, continuous=False):
    """Require the exact same socket, switch variant and complete optical group."""
    if len(keys)<2:
        return None
    expected = tuple(sorted(keys))
    first = lamps[keys[0]]
    field = "projectionAssembly"
    if first.get(field, (None,))[0] != expected:
        field = "projectionLocal"
    verified = first.get(field)
    if not verified or verified[0]!=expected or (continuous and not verified[2]):
        return None
    paths = set()
    for key in keys:
        d = switches.get(key,{})
        if (d.get("mode")!="switch" or not d.get("joint")
                or lamps[key].get(field)!=verified or d.get("sharedSwitch")
                or d.get("contact") or d.get("pairedFrom") or d.get("slot") is None):
            return None
        paths.add((d["joint"],d.get("requested"),d["slot"],d.get("channel"),d.get("role")))
    return verified[1] if len(paths)==1 else None
