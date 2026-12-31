"""Choose the selected kit's linked surfaces on a disposable GLB document."""


def select_links(doc, choice):
    """Filter without mutating shared meshes, primitive indices or node objects."""
    meta = doc.get("extras", {})
    if not isinstance(meta, dict) or not meta.get("liveryLinks"):
        return doc
    if choice is None:
        choice = meta.get("defaultLivery", 0)
    if type(choice) is not int or not 0 <= choice <= 256:
        raise ValueError("Invalid source livery selection.")
    meshes = list(doc["meshes"])
    empty = set()
    for i, mesh in enumerate(meshes):
        primitives = mesh["primitives"]
        selected, indices = [], []
        ids = mesh.get("_source_primitives", range(len(primitives)))
        for number, item in zip(ids, primitives, strict=True):
            fields = item.get("extras")
            if isinstance(fields, dict):
                enabled = fields.get("gta5LiveryChoices")
                disabled = fields.get("gta5LiveryHidden")
                if enabled is not None and (not isinstance(enabled, list) or choice not in enabled):
                    continue
                if isinstance(disabled, list) and choice in disabled:
                    continue
            selected.append(item)
            indices.append(number)
        if len(selected) != len(primitives):
            meshes[i] = dict(mesh, primitives=selected, _source_primitives=indices)
            if not selected:
                empty.add(i)
    doc["meshes"] = meshes
    if empty:
        nodes = list(doc["nodes"])
        for i, node in enumerate(nodes):
            if node.get("mesh") in empty:
                nodes[i] = dict(node)
                del nodes[i]["mesh"]
        doc["nodes"] = nodes
    return doc
