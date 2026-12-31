"""Inspect the compiler's rigid openings on the current viewport geometry."""
from collections import defaultdict
from copy import deepcopy

import numpy as np

from activity import read_task, CancelledError
from donor_overlays import Scene
from hinge_controls import HingeControls
from hinge_preview import Space, Travel, isolated_parts

LABELS = {
    "door_left":"Left front", "door_right":"Right front",
    "door_left_rear":"Left rear", "door_right_rear":"Right rear",
    "hood":"Hood", "trunk":"Trunk or tailgate",
}


def _assignments(doc, data, config, donor, rows, *, preview_origins=True):
    """Use only supported joints and the same fit, damage and glass conditions as export."""
    import articulation
    from complex_drawable import scene_instances
    from deformation_lattice import DamageMap
    from donor_profiles import require
    from reference_data import reference
    from reference_fragment import ReferenceFragment
    from vehicle_scene import affine
    path, ref = reference(require(donor)+".zft")
    bones = ref["drawable"]["skeleton"]
    options = articulation.options(config)
    placement = np.asarray(scene_instances(doc,config,ref,placement_only=True))
    orientation = np.asarray(affine({"rotation":config["orientation"]}))
    if config.get("retain_donor_windows") or options.get("mode")=="legacy":
        from panels import assignments, JOINTS
        instances = scene_instances(doc,config,ref,with_nodes=True)
        rig = articulation.Rig(selected=assignments(doc,config,instances))
        table = {bone["name"]:bone for bone in bones}
        for role in set(rig.selected.values()):
            joint = JOINTS[role]
            rig.joints[role] = joint
            rig.details[role] = dict(anchor=joint,pivot=table[joint]["pivot"],basis="Legacy rigid panel")
    else:
        def make_plan(settings):
            return articulation.plan(doc,data,settings,ref,ReferenceFragment(path),rows,DamageMap.from_stock(donor))
        rig = make_plan(config)
        # Re-evaluate the *same* roots without explicit hinge coordinates only
        # when needed. A different joint is never a reset for the current one.
        manual = set(options.get("pivots", {})).intersection(LABELS)
        if preview_origins and manual:
            automatic = deepcopy(config)
            for role in manual:
                automatic["articulation"]["pivots"].pop(role)
            try:
                baseline = make_plan(automatic)
            except (OSError, ValueError, TypeError, KeyError, IndexError):
                baseline = None
            if baseline:
                for role in manual.intersection(rig.joints):
                    if baseline.joints.get(role) == rig.joints[role]:
                        detail = baseline.details[role]
                        if detail["basis"] == "Source hinge":
                            rig.details[role]["previewSource"] = detail.get("requestedPivot", detail["pivot"])
    return rig,bones,placement,orientation


def _parents(rig, bones):
    """Trace sliders, fixed glass inserts and visual joints to the moving root."""
    owners = {}
    for role, name in rig.joints.items():
        if role in LABELS:
            owners[name] = owners[rig.details[role]["anchor"]] = role
    table = {bone["name"]: bone for bone in bones}
    for name in table:
        cursor, seen = name, set()
        while cursor not in owners and cursor not in seen:
            seen.add(cursor)
            parent = table[cursor]["parent"]
            if parent is None or not 0 <= parent < len(bones):
                break
            cursor = bones[parent]["name"]
        if cursor in owners:
            owners[name] = owners[cursor]
    return owners


def _indices(rig, owners, key, size):
    """Mixed primitives move by source vertex identity. Never reindex an edited mesh."""
    role = rig.selected.get(key) or owners.get(rig.panes.get(key))
    fixed = rig.fixed_glass.get(key)
    static = rig.static_vertices.get(key)
    if not fixed and not static:
        return {role:slice(None)} if role in LABELS else {}
    labels = np.zeros(size, dtype=np.uint8)
    ids = {role:i for i,role in enumerate(LABELS,1)}
    labels[:] = ids.get(role,0)
    if static:
        labels[list(static)] = 0
    for vertex, joint in (fixed or {}).items():
        labels[vertex] = ids.get(owners.get(joint),0)
    return {role:np.flatnonzero(labels==n) for role,n in ids.items() if np.any(labels==n)}


class Pose:
    """Studio travel paths always start with immutable closed positions and normals."""
    def __init__(self, doc, scene, rig, bones, placement, orientation):
        self.base = self.parts = scene.parts
        self.isolated = None
        self._visible = {}
        self.groups = defaultdict(list)
        self.hinges, self.offsets, self.messages = {}, {}, {}
        self.contacts = defaultdict(list)
        self.space = Space(scene, placement, orientation)
        self.axes = self.space.axes
        self.fitted, self.imported, self.donor = {}, {}, {}
        self.bounds = {}
        owners = _parents(rig,bones)
        table = {bone["name"]: bone for bone in bones}
        for name, target in rig.targets.items():
            if name in owners:
                self.contacts[owners[name]].append(target)
        for k, pair in enumerate(scene.keys):
            if k in getattr(scene.parts,"wheel_instances",{}) or scene.parts.wheels[k] or not pair:
                continue
            node, j = pair
            mesh, _, v, n, ix = scene.parts[k]
            raw = doc["meshes"][mesh].get("_source_primitives")
            key = node, raw[j] if raw is not None else j
            for role, ids in _indices(rig, owners, key, len(v)).items():
                if role not in rig.joints:
                    continue
                # A simplified LOD can still carry orphaned vertices.
                if not isinstance(ids, slice):
                    if not np.isin(ix, ids).reshape(-1, 3).all(axis=1).any():
                        continue
                self.groups[role].append((k, ids, v[ids].copy(), n[ids].copy()))
        for role in LABELS:
            if role not in self.groups:
                self.messages[role] = next((msg.partition(":")[2].strip() for msg in rig.warnings
                    if msg.startswith(role+":")), "No matching part and hinge in this view.")
                continue
            detail = rig.details[role]
            fitted = self.fitted[role] = Travel.fitted(role, detail["pivot"])
            original = table[detail["anchor"]].get("pivot")
            if original is not None:
                self.donor[role] = Travel.fitted(role, original)
            imported = detail.get("previewSource")
            if detail["basis"] == "Source hinge":
                imported = detail.get("requestedPivot", detail["pivot"])
            if imported is not None:
                self.imported[role] = Travel.fitted(role, imported)
            self.bounds[role] = self.space.bounds(self.groups[role])
            self.hinges[role] = self.space.point(fitted.pivot)
            self.offsets[role] = np.zeros(3)
            self.messages[role] = "Joint    "+detail["anchor"]+"\n"+detail.get("ownership",detail["basis"])
        self.travel = self.fitted.copy()
        self.angles = dict.fromkeys(self.hinges, 0)
        self.values = dict.fromkeys(self.hinges, 0)

    def _channels(self):
        if not hasattr(self.base, "pose_dirty"):
            self.base.pose_dirty = set()
            self.base.pose_turns = {}

    def isolate(self, role=None):
        """Return a temporary index view. The complete model remains owned by Studio."""
        self._channels()
        if role is None:
            self.parts, self._visible = self.base, {}
        else:
            self.parts, self._visible = isolated_parts(self.base, self.groups[role])
        self.isolated = role
        return self.parts

    def contains(self, surface):
        ids = self._visible.get(surface.index)
        return isinstance(ids, slice) or (ids is not None and np.isin(surface.indices, ids).all())

    def set(self, role, degrees, *, travel=None):
        if role not in self.groups or (degrees == self.values[role] and travel is None):
            return
        if travel is not None:
            self.travel[role] = travel
            self.hinges[role] = self.space.point(travel.pivot)
        profile = self.travel[role]
        pivot = self.hinges[role]
        turn, shift = self.space.motion(profile, degrees)
        self.offsets[role] = shift
        self.values[role] = degrees
        self.angles[role] = 0 if profile.sliding else degrees
        self._channels()
        for k, ids, vertices, normals in self.groups[role]:
            _, _, v, n, _ = self.parts[k]
            turns = self.parts.pose_turns.setdefault(k, {})
            if degrees:
                v[ids] = (vertices-pivot) @ turn.T + pivot + shift
                n[ids] = normals @ turn.T
                turns[role] = ids, turn
            else:
                v[ids], n[ids] = vertices, normals
                turns.pop(role, None)
            self.parts.pose_dirty.add(k)


class PanelPreview(HingeControls):
    def __init__(self, ui, layout):
        super().__init__(ui, layout, LABELS)

    def prepare(self):
        ui = self.ui
        self.clear()
        if not ui.p:
            self.summary.setText("Open a vehicle first.")
            return
        try:
            ui.sync()
            cfg = deepcopy(ui.p["config"])
            doc,blob,rows,donor = ui.doc,ui.data,ui.view.rows,ui.p["template"]
            scene = Scene(ui.view.parts,ui.view.source_bounds,ui.view.part_keys,cfg,{},0.)
            pose = read_task(ui,"Fitting moving parts…",lambda:Pose(
                doc,scene,*_assignments(doc,blob,cfg,donor,rows)))
            if scene.parts is not ui.view.parts or doc is not ui.doc:
                raise ValueError("The viewport changed. Check openings again.")
        except CancelledError:
            return
        except (OSError,ValueError,TypeError,KeyError,IndexError,np.linalg.LinAlgError) as exc:
            self.summary.setText("Preview unavailable")
            self.issue.setToolTip("")
            self.issue.setText(str(exc))
            self.issue.show()
            return
        self.bind(pose, cfg)
