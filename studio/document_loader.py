"""Prepare source data before changing the current document or touching Qt."""
from pathlib import Path
import tempfile
from project import (HOME, new, load, detect_wheels, read_geometry_source, digest,
                     project_directory, save, unpack)
from vehicle_identity import migrate


def read_document(path, *, review=False):
    if path.suffix.lower() == ".vadd":
        path = unpack(path)
    imported = path.suffix.lower() in (".glb", ".gltf")
    if imported:
        path=path.absolute()
        doc,data=read_geometry_source(path)
        p=new(path,document=doc)
    else:
        p=load(path)
    src = Path(p["source"])
    if not src.is_absolute():
        src = (path.parent / src).resolve(strict=True)
        if not src.is_relative_to(path.parent.resolve()):
            raise ValueError("Project source must be inside the project directory")
        p["source"] = str(src)
    source_profile = False
    if imported and (HOME / "profiles.json").exists():
        match = load(HOME / "profiles.json").get(digest(src))
        if match:
            source_profile = True
            p.update(match)
    migrate(p)
    if not imported:
        doc, data = read_geometry_source(src)
    cfg = p["config"]
    if cfg.get("anchor_only") or getattr(doc,"_recovered_wheels",None) and cfg["wheels"]:
        from fit_scene import upgrade_automatic_hubs
        upgrade_automatic_hubs(doc,data,cfg)
    if imported and not cfg["wheels"]:
        from fit_scene import auto_fit
        cfg.update(auto_fit(doc, data, cfg) or detect_wheels(doc))
    if imported:
        extras = doc.get("asset", {}).get("extras", {})
        if isinstance(extras, dict):
            for key in ("author", "license"):
                if not p[key] and isinstance(extras.get(key), str):
                    p[key] = extras[key]
        if not review and not source_profile and cfg.get("wheels"):
            from import_rules import apply_verified
            apply_verified(p, doc, data)
            if getattr(doc,"_recovered_wheels",None) and not cfg.get("anchor_only"):
                from wheel_assembly import plan
                try:
                    selection=plan(doc,data,dict(cfg,wheel_source="imported"))
                except ValueError:
                    pass  # The source checker reports incomplete assemblies.
                else:
                    if {"rims","tyres"}<=set(selection.components):
                        cfg["wheel_source"]="imported"
    return path, imported, p, src, doc, data, source_profile


def create_document(project, *, folder=None):
    """Use a fresh library directory, including for repeated drops of the same model."""
    if folder is None:
        folder = Path(tempfile.mkdtemp(prefix="model-", dir=project_directory()))
    target = folder / "import.vehicle"
    save(target, project)
    return target
