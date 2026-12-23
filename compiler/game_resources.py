"""Local, versioned resource profiles. No executable discovery outside a selected tree."""
import workspace_paths
import hashlib
import json
import os
import tempfile
from pathlib import Path
from vehicle_runtime.platform_support import local_app_data

BUILD = "1.0.2.1"
FIELDS = ("directory", "title", "catalog", "changeset", "vise")
LABELS = ("Original game files", "Title executable", "Component catalog", "Startup XML", "Vise Forge profiles")


def home():
    return local_app_data() / "VehicleForge"


def read(base=None):
    path = workspace_paths.root(base or home()) / "GameData" / "profiles-v1.json"
    if not path.exists():
        return {"schema": 1, "active": "", "profiles": {}}
    try:
        if path.stat().st_size > 1024**2:
            raise ValueError()
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["schema"] != 1 or not isinstance(data["profiles"], dict):
            raise ValueError()
        for name, row in data["profiles"].items():
            if not name.strip() or row.get("build") != BUILD or any(
                not isinstance(row.get(k, ""), str) for k in FIELDS
            ):
                raise ValueError()
        if data["active"] != "" and data["active"] not in data["profiles"]:
            raise ValueError()
        return data
    except (ValueError, KeyError, AttributeError, TypeError) as exc:
        raise ValueError("Invalid resource profiles. Restore profiles-v1.json or move it aside and reopen settings.") from exc


def check_output(directory):
    for p in (directory, *directory.parents):
        if p.is_symlink() or p.is_junction() or (p/".git").exists():
            raise ValueError("Reference data must be outside Git and linked directories.")


def write_json(path, data):
    check_output(path.parent)
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        tmp = Path(handle.name)
    try:
        tmp.write_bytes(payload)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def save(name, fields, *, remove=False, activate=True):
    name = name.strip()
    if not name or len(name) > 80 or not name.isprintable():
        raise ValueError("Enter a profile name with 1 to 80 printable characters.")
    data = read()
    rows = data["profiles"]
    if remove:
        del rows[name]
        if data["active"] == name:
            data["active"] = ""
    else:
        row = {k: fields.get(k, "").strip() for k in FIELDS}
        for key in FIELDS:
            if row[key] and not Path(row[key]).is_absolute():
                raise ValueError("Choose an absolute path for " + key)
        if any(other.casefold() == name.casefold() and other != name for other in rows):
            raise ValueError("A profile with that name already exists.")
        rows[name] = dict(row, build=BUILD)
        if activate:
            data["active"] = name
    if len(json.dumps(data, ensure_ascii=False, indent=2).encode()) > 1024**2:
        raise ValueError("Resource profile list is full.")
    write_json(workspace_paths.root(home())/"GameData"/"profiles-v1.json", data)


def cache_path(base=None, row=None):
    base = base or home()
    data = read(base) if row is None else None
    base = workspace_paths.root(base)
    if row is None:
        if not data["active"]:
            if (base/"GameData"/"profiles-v1.json").exists():
                return base/"GameData"/"offline.json"
            return base/"reference-v1.json"
        row = data["profiles"][data["active"]]
    return base/"GameData"/cache_key(row)


def cache_key(row):
    inputs = [BUILD, *(row.get(k, "") for k in ("title", "catalog", "changeset"))]
    key = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    return "reference-"+key+".json"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def detect_title(directory, *, require_complete=False):
    """Locate a compatible title before expensive dependency or resource preparation."""
    from vehicle_runtime.compatibility import TITLE
    from local_game_resources import LocalGameResources
    root=Path(directory).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Select the directory containing the original game files.")
    managed=workspace_paths.root(home())
    direct=root/"game_scarlett_master.exe"
    if direct.is_file() and not direct.is_symlink() and digest(direct)==TITLE:
        paths=[direct]
    else:
        paths=[]
        for folder,dirs,files in root.walk():
            dirs[:]=[n for n in dirs if folder/n!=managed and not (folder/n).is_symlink() and not (folder/n).is_junction()]
            for name in files:
                path=folder/name
                if path.suffix.casefold()==".exe" and path.is_file() and not path.is_symlink() and digest(path)==TITLE:
                    paths.append(path)
    if len(paths)!=1:
        if paths:
            raise ValueError("Several compatible game executables were found. Select the folder containing one original game installation.")
        raise ValueError("No compatible game executable found. Select the folder containing the supported 1.0.2.1 original game files.")
    if require_complete:
        reader=LocalGameResources(paths[0])
        for archive in ("levels.rpf","packs.rpf","data.rpf"):
            reader.archive(archive)
    return paths[0]


def discover(directory, *, authorized_provider_port=None, authorized_protected_read=False, progress=lambda message:None, title_hint=None):
    from reference_data import CATALOG_SHA, CHANGESET_NAMES, changeset_checksums, validated_changeset
    from vehicle_runtime.compatibility import TITLE
    import zipfile
    import zlib
    from provider_inputs import ExposedInputs
    from local_game_resources import LocalGameResources
    exposed = ExposedInputs()
    changesets = changeset_checksums()
    root = Path(directory).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Select a local game data directory.")
    progress("Detecting game files…")
    managed=workspace_paths.root(home())
    matches = {k: [] for k in FIELDS[1:]}
    if title_hint is not None:
        candidate=Path(title_hint).resolve(strict=True)
        if not candidate.is_relative_to(root) or digest(candidate)!=TITLE:
            raise ValueError("The selected game executable changed during preparation.")
        matches["title"].append(candidate)
    warnings = []
    bundles = []
    for folder, dirs, names in root.walk(on_error=lambda e: warnings.append(str(e))):
        dirs[:] = [n for n in dirs if folder/n!=managed and not (folder/n).is_symlink() and not (folder/n).is_junction()]
        for n in names:
            path = folder/n
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                size = path.stat().st_size
                if size == 581576 and digest(path) == CATALOG_SHA:
                    matches["catalog"].append(path)
                elif size in changesets and digest(path) == changesets[size]:
                    matches["changeset"].append(path)
                elif n.casefold() in CHANGESET_NAMES:
                    try:
                        validated_changeset(path)
                    except (OSError,ValueError) as exc:
                        warnings.append(f"{n}: {exc}")
                    else:
                        matches["changeset"].append(path)
                elif size in (458752, 122824):
                    with path.open("rb") as stream:
                        exposed.inspect(size, stream)
                elif n.lower().endswith(".zip"):
                    bundles.append(path)
                elif title_hint is None and n.lower().endswith(".exe") and digest(path) == TITLE:
                    matches["title"].append(path)
                elif n == BUILD+".json" and (folder/("natives."+n)).is_file():
                    matches["vise"].append(folder)
            except OSError as exc:
                warnings.append(str(exc))
    if not matches["catalog"] or not matches["changeset"]:
        for path in bundles:
            try:
                exposed.bundle(path)
            except (OSError, EOFError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error):
                warnings.append("Skipped unreadable provider ZIP: " + path.name)
        exposed.complete(matches, warnings)
    progress("Reading game resources…")
    reader=LocalGameResources(matches["title"][0]) if len(matches["title"])==1 else None
    if reader:
        for field,lookup in (("changeset",reader.cached_changeset),("catalog",reader.cached_catalog)):
            if not matches[field]:
                cached=lookup()
                if cached is not None:
                    matches[field].append(cached)
                    warnings.append("Reused a verified workspace "+("startup META/XML." if field=="changeset" else "component catalog."))
    port = os.environ.get("VEHICLE_FORGE_STOCK_PORT")
    if port and not matches["changeset"] and len(matches["title"]) == 1:
        if authorized_provider_port != port:
            warnings.append("Local stock provider was not contacted. Confirm authorization in "
                            "Scan and prepare, or select an authorized export under Advanced.")
        else:
            from http.client import HTTPException
            from provider_inputs import fetch_stock_changeset
            try:
                matches["changeset"].append(fetch_stock_changeset(
                    port, authorized_provider_port=authorized_provider_port))
            except (HTTPException, OSError, ValueError) as exc:
                warnings.append(f"Local stock provider failed ({type(exc).__name__}). "
                                "Check VEHICLE_FORGE_STOCK_PORT and stock access or use Advanced.")
            else:
                warnings.append("Verified the original startup changeset from the local provider.")
    if not matches["changeset"] and len(matches["title"]) == 1:
        from provider_inputs import sixng_stock_export
        output = os.environ.get("VEHICLE_FORGE_SIXNG_OUTPUT")
        if output:
            try:
                matches["changeset"].append(sixng_stock_export(output))
            except (OSError, ValueError, RecursionError):
                warnings.append("Check VEHICLE_FORGE_SIXNG_OUTPUT and the original common index for 1.0.2.1, or use Advanced.")
            else:
                warnings.append("Verified the original startup changeset from SixNG output.")
    if reader and not matches["changeset"]:
        try:
            path,note=reader.changeset(authorized_protected_read=authorized_protected_read)
        except (OSError,ValueError,zlib.error) as exc:
            warnings.append(f"Could not prepare the stock startup META/XML: {exc}")
        else:
            matches["changeset"].append(path)
            warnings.append(note)
    if reader and not matches["catalog"]:
        try:
            path,note=reader.catalog()
        except (OSError,ValueError,zlib.error) as exc:
            warnings.append(f"Could not prepare the component catalog: levels.rpf does not expose the verified catalog streams. {exc}")
        else:
            matches["catalog"].append(path)
            warnings.append(note)
    row = {"directory": str(root)}
    for k, paths in matches.items():
        if len(paths) == 1:
            row[k] = str(paths[0])
        elif len(paths) > 1:
            if k in ("catalog", "changeset"):
                row[k] = str(sorted(paths)[0])  # all candidates match supported fingerprints
            else:
                warnings.append(f"Multiple {k} matches. Choose one under Advanced.")
    return row, warnings


def reuse_selected_originals(row, previous):
    """Reuse a saved Advanced selection only for the same discovered title."""
    from reference_data import catalog_checksums, validated_changeset, validated_input
    notes = []
    if not row.get("title") or not previous.get("title"):
        return notes
    try:
        same_title = Path(row["title"]).resolve() == Path(previous["title"]).resolve()
    except OSError:
        return notes
    if not same_title:
        return notes
    from local_game_resources import LocalGameResources
    reader=LocalGameResources(row["title"])
    for field, validate, label, archive in (
        ("catalog", lambda path: validated_input(path,catalog_checksums().values(),"component catalog PSO"),
         "component catalog PSO","levels.rpf"),
        ("changeset", validated_changeset, "ccs_core_vehicle_nonrpf.meta","common.rpf"),
    ):
        path = previous.get(field)
        if row.get(field) or not path or not Path(path).is_absolute():
            continue
        try:
            validate(path)
            if not reader.input_current(Path(path),archive):
                raise ValueError("Original archive changed")
        except (OSError, ValueError):
            notes.append(f"Saved {label} or its original archive has changed. Retry automatic preparation or select an authorized existing file.")
        else:
            row[field] = path
            notes.append(f"Verified the saved {label} for this title.")
    return notes


def diagnostics(row):
    from vehicle_runtime.compatibility import TITLE, COMPONENTS
    from reference_data import catalog_checksums, validated_changeset
    messages = []
    def check(path, expected, label):
        try:
            if not path.is_file():
                messages.append("Missing " + label)
            elif expected and digest(path) not in expected:
                messages.append("Incompatible " + label)
            else:
                return True
        except OSError as exc:
            messages.append(f"{label}: {exc}")
        return False
    title = Path(row.get("title",""))
    if check(title, (TITLE,), "title executable"):
        messages.append("Detected build " + BUILD)
        for name in ("levels.rpf", "packs.rpf", "data.rpf"):
            check(title.parent/name, None, name + (" (independent handling)" if name=="data.rpf" else ""))
    catalog_ready = check(Path(row.get("catalog","")), catalog_checksums().values(), "original component catalog")
    changeset_path=Path(row.get("changeset",""))
    changeset_ready=False
    if changeset_path.is_file():
        try:
            validated_changeset(changeset_path)
        except (OSError,ValueError) as exc:
            messages.append(f"Startup XML: {exc}")
        else:
            changeset_ready=True
    else:
        messages.append("Missing original startup XML")
    if catalog_ready:
        messages.append("Verified the component catalog input.")
    else:
        messages.append("For native compilation, supply the authorized 458,752-byte catalog prefix from levels.rpf "
                        "or the complete 581,576-byte baseline PSO as a readable file or in an unencrypted provider ZIP.")
    if changeset_ready:
        messages.append("Verified the original ccs_core_vehicle_nonrpf.meta.")
    else:
        messages.append("For installation and native startup, supply the authorized 1,590-byte export of "
                        "common:/changesets/ccs_core_vehicle_nonrpf.meta from common.rpf as a readable file or in a provider ZIP. "
                        "The verified 1,594-byte form and formatting-only exports of the same stock document are also accepted.")
    if row.get("vise"):
        for name, expected in COMPONENTS.items():
            if name.startswith("profiles/"):
                check(Path(row["vise"])/Path(name).name, (expected,), name)
    else:
        messages.append("Vise Forge profiles optional for offline editing.")
    if not catalog_ready or not changeset_ready:
        messages.append("Ask your authorized resource provider for the missing originals and rescan the original game files. "
                        "Advanced can select original files outside the scanned folder.")
    return messages


def has_index(base):
    try:
        return cache_path(base).is_file()
    except (OSError, ValueError):
        return False
