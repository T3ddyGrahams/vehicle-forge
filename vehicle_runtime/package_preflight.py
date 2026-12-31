"""Read-only package review shared by compile/install and cross-profile copy."""
import re
from .core import HOME, load, model_hash
from reference_data import stock_ids
from . import library, runners
from .package_status import revision


def manifest(path):
    file = path/"package.json"
    library.ordinary_path(file)
    if not file.is_file() or file.stat().st_size > 4 * 1024**2:
        raise ValueError("Invalid resource manifest")
    row = load(file)
    if not isinstance(row, dict):
        raise ValueError("Expected a package object")
    return row


def inspect_package(source, base, expected, stock, profile=None):
    from native_preflight import check_package
    from metadata_control import hash32
    from donor_profiles import supported, check_inputs
    if not re.fullmatch("[a-z][a-z0-9_]{1,47}",expected):
        raise ValueError("Invalid project model ID")
    errors, warnings, notes = [], [], []
    revisions = {}
    current = []
    proposed = None
    seen, resources = {}, dict.fromkeys(stock, "original vehicle")
    update = False
    if profile:
        if not runners.supports_startup(profile) or profile["game"] not in ("unconfigured", runners.BUILD):
            errors.append("Incompatible ABI or title. Select a verified player profile for "+runners.BUILD)
        if profile["missing"]:
            errors.append("Repair runner components: "+", ".join(profile["missing"]))
        if 1 not in profile["packages"]:
            errors.append("Runner does not support package version 1. Select a compatible profile.")
        if profile.get("runtime_recovery"):
            errors.append(profile["runtime_recovery"])
        if profile["game"]=="unconfigured":
            warnings.append("Library only. Bind an isolated title before staging.")
        elif profile["error"]:
            errors.append(profile["error"]+" Check Runner profiles.")
    folder = library.installation_folder(base)
    paths = [(p,False) for p in sorted(folder.iterdir())
             if not p.name.startswith(".") and p.is_dir()] if folder.is_dir() else []
    previous = folder/(".previous-"+expected)
    recovery = source == previous and previous.is_dir()
    if recovery:
        warnings.append("Restore the prior version of "+expected+" after an interrupted installation? "
                        "A current version will be saved in history.")
    elif previous.exists():
        errors.append("Use Build > Restore previous vehicle and choose Interrupted installation for "+expected+".")
    for path, incoming in paths+[(source,True)]:
        label = "Incoming" if incoming else path.name
        try:
            row = manifest(path)
            if incoming and "bodyColour" in row:
                if row.get("factorySwatch") is None:
                    warnings.append("Game respray enabled. No unique factory match. This vehicle starts "
                                    "in donor paint. Select Keep source or edited colour in Materials "
                                    "to preserve the preview colour.")
                else:
                    notes.append("Game respray enabled. The initial factory colour may differ from the preview.")
            model = row.get("modelId")
            if not isinstance(model,str) or not re.fullmatch("[a-z][a-z0-9_]{1,47}",model):
                raise ValueError("Invalid model ID")
            if model != (expected if incoming else path.name):
                errors.append(f"{label}: package identity conflict ({model}). Check the folder and model ID.")
            if model in seen:
                errors.append(f"Duplicate model ID {model} in {seen[model]} and {label}. Rename and recompile.")
            seen[model] = label
            replacing = not incoming and path.name == expected
            if replacing:
                update = True
            if type(row.get("version")) is not int or row["version"] != 1:
                errors.append(f"{label}: unsupported package version. Recompile for version 1.")
            if row.get("build") != runners.BUILD:
                errors.append(f"{label}: incompatible title build. Recompile for {runners.BUILD}.")
            if not supported(row.get("donor")) or (row.get("componentCatalog") or {}).get("binding")!="startup":
                errors.append(f"{label}: incompatible donor or missing startup component catalog. Recompile.")
            identity=row.get("identity")
            if not isinstance(identity,dict) or not all(isinstance(identity.get(k),str) and identity[k].strip()
                                                      for k in ("name","version")):
                errors.append(f"{label}: missing package identity. Check name and version.")
            if not replacing:
                for suffix in ("","_hi","_mid","_vehicleinfostr") + (("_handlinginfo",) if row.get("privateHandlingInfo") else ()):
                    stem = model+suffix
                    key = f"{hash32(stem):08x}" if suffix in ("_vehicleinfostr","_handlinginfo") else model_hash(stem)
                    if key in resources or not int(key,16):
                        errors.append(f"Native hash conflict: {stem} / {resources.get(key,'reserved')} ({key}). Rename and recompile.")
                    resources[key] = stem
                if row.get("modelHash") != model_hash(model):
                    errors.append(f"{label}: incorrect native model hash for {model}. Recompile.")
            required = [model+s for s in (".zft","_hi.zft","_mid.zft","_vehicleinfostr.zmt")]
            if row.get("privateHandlingInfo"):
                required.append(model+"_handlinginfo.zmt")
            for name in required+["startup.body"]:
                if not (path/name).is_file():
                    errors.append(f"{label}: missing {name}. Restore the complete package.")
            checked = library.check_build(path)
            if incoming:
                if checked.get("retainDonorWindows"):
                    from reference_data import environment
                    check_inputs(checked["donor"],environment(HOME,compile_only=True)["archive"])
                check_package(path,model)
                notes.append(f"{model} · {identity['name']} · {identity['version']} · {row['modelHash']}")
                revisions[".incoming"] = revision(checked)
                if recovery:
                    library.package_inventory(path, checked)
                    revisions[".recovery"] = revisions[".incoming"]
                proposed = checked
            else:
                current.append(checked)
                revisions[path.name] = revision(checked)
                if replacing:
                    library.package_inventory(path,checked)
                    notes.append(f"Update {model} (currently {identity['version']}). Confirm replacement for an unrelated project or change the model ID.")
                    del seen[model]
        except (OSError,ValueError,TypeError,KeyError,AttributeError,IndexError) as exc:
            errors.append(f"{label}: {exc}. Restore or recompile the package.")
    if proposed and not errors and not (base/"multi-host.json").is_file():
        try:
            library.session_labels([r for r in current if r["modelId"] != expected] + [proposed])
        except ValueError as exc:
            errors.append(str(exc))
    elif proposed and not errors:
        from .startup import check_capacity
        try:
            space = check_capacity(base, current, source, proposed)
            if space:
                notes.append(f"Startup metadata · {space['models']} add-ons · "
                             f"{space['main']:,} bytes in the main area and {space['tail']:,} bytes "
                             "in the separate tail area remain. Space per vehicle varies.")
                if space.get("verifiedBlockBytes"):
                    notes.append(f"Compressed startup block verified · {space['verifiedBlockBytes']:,} bytes.")
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            errors.append(f"Startup check failed. {exc}")
    return dict(errors=errors,warnings=warnings,notes=notes,operation="Recover" if recovery else "Update" if update else "Install",revisions=revisions)


def review(source,key,model):
    base = runners.directory(key)
    errors = []
    profile = None
    local = key == runners.REFERENCE and not (base/"multi-host.json").exists()
    if not local:
        try:
            profile = runners.inspect(key,display=True)
        except (OSError,KeyError,ValueError,TypeError) as exc:
            errors.append(f"Check selected runner and its components: {exc}")
    stock = set()
    try:
        stock = {s.zfill(16) for s in stock_ids(HOME)}
        if len(stock)!=327:
            errors.append("Invalid original model index. Regenerate Game Data & Resources.")
    except (OSError,ValueError,KeyError,TypeError) as exc:
        errors.append(f"Prepare Game Data & Resources: {exc}")
    report = inspect_package(source,base,model,stock,profile)
    if local:
        report["warnings"].append("Local library only. Configure a runner before staging.")
    report["errors"].extend(errors)
    try:
        label = runners.label(key)
    except (OSError,ValueError,TypeError,KeyError):
        label = key
    report["notes"].insert(0,"Runner profile: "+label)
    return report
