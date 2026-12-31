"""Convert an OPEN vehicle fragment in bind pose into an ordinary editable GLB."""
from collections import defaultdict
from pathlib import Path
import hashlib
import io
import os
import json
import re
import struct
import tempfile
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image
from gta5_archive import discover
from gta5_stream import TOTAL, tick, same, available


def package_scope(key):
    """Match OPEN DLC, stream/data and loose layouts without crossing into sibling packs."""
    folders = key.split("/")[:-1]
    for marker in ("dlc.rpf", "stream"):
        if marker in folders:
            stop = len(folders) - folders[::-1].index(marker)
            if marker == "stream":
                stop -= 1
            return "".join(part+"/" for part in folders[:stop]), marker
    return key[:-len(Path(key).name)], "loose"


def belongs(path, scope):
    prefix, layout = scope
    if not path.startswith(prefix):
        return False
    folders = path[len(prefix):].split("/")[:-1]
    if any(part.endswith((".zip", ".rar", ".7z")) or part == "dlc.rpf" for part in folders):
        return False
    if layout == "loose":
        return not folders or folders[0] == "data"
    if layout == "stream":
        return not folders or folders[0] in ("stream", "data")
    return True


def vehicle_and_kit_names(metadata, scope):
    """Distinguish complete models from tuning fragments in this package only."""
    vehicles, parts = set(), set()
    for path, data in metadata.items():
        if not belongs(path, scope):
            continue
        try:
            root = xml(data)
        except (ET.ParseError, ValueError, LookupError):
            # Incomplete optional metadata cannot safely disqualify a model.
            continue
        if Path(path).name == "carcols.meta":
            for group in ("visibleMods", "linkMods"):
                parts.update((node.text or "").strip().lower() for node in
                             root.iterfind(f".//Kits/Item/{group}/Item/modelName"))
        else:
            vehicles.update((node.text or "").strip().lower() for node in
                            root.iterfind(".//InitDatas/Item/modelName"))
    return vehicles, parts


def kit_fragment(stem, names):
    vehicles, parts = names
    model = Path(stem).name.lower()
    if model in vehicles:
        return False
    # Some DLCs omit carcols, while extracted stream packs often flatten
    # their directories. Never guess from a suffix on a vehicle's model name.
    folders = stem.lower().split("/")[:-1]
    return model in parts or any(part in {"vehiclemods", "vehiclemods.rpf"}
                                 or part.endswith("_mods.rpf") for part in folders)


def _indicator_hints(files, scope):
    """Match carvariations to carcols inside one package. No fallback to a default light."""
    def value(item, tag):
        fields = item.findall(tag)
        if len(fields) != 1 or len(fields[0]):
            return ""
        field = fields[0]
        text = (field.text or "").strip()
        attr = field.get("value", "").strip()
        return "" if attr and text and attr != text else attr or text

    def setting(item, tag):
        token = value(item, tag)
        return int(token) if re.fullmatch(r"[0-9]{1,10}", token) else None

    references, lights = defaultdict(list), defaultdict(list)
    for path, data in files.items():
        kind = Path(path).name
        if kind not in ("carvariations.meta", "carcols.meta") or not belongs(path, scope):
            continue
        try:
            root = xml(data)
        except (ET.ParseError, ValueError, LookupError):
            # An unreadable definition may also own this ID. Do not guess.
            return {}
        if kind == "carvariations.meta":
            for entry in root.iterfind(".//variationData/Item"):
                name = value(entry, "modelName").casefold()
                if name:
                    references[name].append(setting(entry, "lightSettings"))
        else:
            for entry in root.iterfind(".//Lights/Item"):
                key = setting(entry, "id")
                if key is not None:
                    lights[key].append(entry)

    result = {}
    for model, ids in references.items():
        if len(ids) != 1 or len(lights.get(ids[0], ())) != 1:
            continue
        indicators = lights[ids[0]][0].findall("indicator")
        if len(indicators) != 1:
            continue
        packed = value(indicators[0], "color")
        if not re.fullmatch(r"0[xX][0-9a-fA-F]{8}", packed):
            continue
        # The packed ARGB value describes a general lamp, not an emissive
        # surface assignment. Preserve sRGB bytes, independently of power.
        color = tuple(bytes.fromhex(packed[4:]))
        token = value(indicators[0], "intensity")
        try:
            intensity = float(token)
        except ValueError:
            intensity = None
        if intensity is not None and not 0 <= intensity < np.inf:
            intensity = None
        result[model] = (color, intensity)
    return result


def models(files, *, manual=False):
    candidates = defaultdict(dict)
    records = {}
    names = {}
    indicators = {}
    declarations = {k: v for k,v in files.items() if Path(k).name in ("vehicles.meta", "carcols.meta")}
    metadata = {k: v for k,v in files.items() if Path(k).name in
                ("vehicles.meta", "carvariations.meta", "handling.meta")}
    light_metadata = {k: v for k,v in files.items() if Path(k).name in ("carcols.meta", "carvariations.meta")}
    for key, blob in sorted(files.items()):
        if key.endswith(".yft"):
            if key.endswith("_hi.yft") and files.get(key[:-7]+".yft",b"")[:8]==blob[:8]:
                # A companion is implicit only for the same readable edition.
                continue
            if len(blob)<8:
                continue
            version, = struct.unpack_from("<I", blob, 4)
            if blob[:4] != b"RSC7" or version not in (162, 171):
                continue
            edition = "Enhanced" if version == 171 else "Legacy"
            if manual:
                yield key, edition
                continue
            stem = key[:-4].removesuffix("_hi")
            scope = package_scope(key)
            if scope not in names:
                names[scope] = vehicle_and_kit_names(declarations, scope)
                indicators[scope] = _indicator_hints(light_metadata, scope)
            if kit_fragment(stem, names[scope]):
                continue
            high = files.get(stem+"_hi.yft")
            if high is not None and high[:8] != blob[:8]:
                high = None
            # An identical selected fragment is evidence for aliases, even with
            # different filenames. Never collapse different liveries on name alone.
            if scope not in records:
                records[scope] = tuple(sorted((Path(k).name, hashlib.sha256(data).digest())
                                       for k,data in metadata.items() if belongs(k, scope)))
            sidecars = records[scope]
            textures = files.get(stem+".ytd")
            rank = (bool(textures), any(n=="vehicles.meta" for n,_ in sidecars),
                    not key.endswith("_hi.yft"), bool(high), len(high or blob))
            fingerprint = hashlib.sha256(high or blob).digest()
            signature = (fingerprint, hashlib.sha256(textures).digest() if textures else None)
            # Equal geometry and base textures can still have different paint,
            # handling or dictionary bindings. Keep all distinct metadata sets.
            options = candidates[signature]
            model = Path(stem).name
            variant = (model, sidecars, indicators[scope].get(model)) if sidecars else None
            if variant not in options or options[variant][0] < rank:
                options[variant] = rank, key, edition
    editions = defaultdict(list)
    textured = {fp for fp,txd in candidates if txd is not None}
    for (fingerprint, txd), options in candidates.items():
        # A plain replacement of a single fully described vehicle is an alias.
        if len(options) == 2 and None in options:
            del options[None]
        for rank, key, edition in options.values():
            if txd is None and key.endswith("_hi.yft") and fingerprint in textured:
                continue
            identity = key
            scope = package_scope(key)
            sidecars = records[scope]
            if scope[1] == "dlc.rpf" and {"vehicles.meta","carvariations.meta"} <= {n for n,_ in sidecars}:
                model = Path(key).stem.removesuffix("_hi")
                identity = (Path(key).stem, sidecars, indicators[scope].get(model))
            editions[identity].append((rank, key, edition))
    for variants in editions.values():
        if len(variants)==2 and len({v[2] for v in variants})==2:
            variants = [max(variants, key=lambda v:(v[0][:4], v[2]=="Enhanced"))]
        for _,key,edition in variants:
            yield key, edition


def xml(data):
    if b"<!DOCTYPE" in data.upper():
        raise ValueError("Unexpected XML document type")
    return ET.fromstring(data.translate(None, bytes(i for i in range(32) if i not in (9,10,13))))


def companion_files(files, scope, requested, version, remaining):
    """Allow declared companions, never another car's DLC, unrelated archives or linked paths."""
    from gta5_stream import read_stream, MEMBER
    if not requested:
        return
    prefix = scope[0]
    # Check shared folders beside nested stream/data or dlc.rpf in the selected container.
    roots = {""}
    for i, piece in enumerate(prefix.split("/")[:-1]):
        lead = "/".join(prefix.split("/")[:i+1])+"/"
        if piece.endswith((".zip",".rar",".7z")):
            roots = {lead}
        elif piece not in ("dlc.rpf","stream") and not piece.endswith(".rpf"):
            roots.add(lead)
    containers = {path+sub for path in roots for sub in ("","shared/","textures/")}
    nearby = {k:v for k,v in files.items() if Path(k).name in requested
              and k[:-len(Path(k).name)] in containers and not belongs(k,scope)
              and v[:4]==b"RSC7" and v[4:8]==version}
    if nearby:
        yield nearby
        requested = requested - {Path(k).name for k in nearby}
        remaining -= sum(map(len,nearby.values()))
    source = getattr(files,"location",None)
    if not requested or not source or source.is_dir():
        return
    # Match exact, single-component names. Do not enumerate a download directory.
    adjacent = {}
    root = source.parent
    for folder in (root,root/"shared",root/"textures"):
        if not folder.is_dir() or folder.resolve()!=folder:
            continue
        for filename in sorted(requested):
            if not re.fullmatch(r"[a-z0-9_#$.-]{1,128}(?:[+]hi)?[.]ytd",filename):
                continue
            candidate = folder/filename
            if not candidate.is_file() or candidate.resolve()!=candidate:
                continue
            with candidate.open("rb") as stream:
                if stream.read(8)!=b"RSC7"+version:
                    continue
                stream.seek(0)
                data = read_stream(stream,os.fstat(stream.fileno()).st_size,
                                   "Reading companion dictionaries",ceiling=min(remaining,MEMBER))
                adjacent[candidate.relative_to(root).as_posix()] = data
                remaining -= len(data)
    if adjacent:
        yield adjacent


def shared_files():
    for value in os.getenv("VEHICLE_FORGE_GTAV_TEXTURES","").split(os.pathsep):
        if not value.strip():
            continue
        path = Path(value.strip()).expanduser()
        if not path.exists():
            raise ValueError("Check VEHICLE_FORGE_GTAV_TEXTURES. Missing path: "+str(path))
        yield discover(path)


def resources(files, key, *, dependencies=None):
    stem = key[:-4].removesuffix("_hi")
    name = Path(stem).name
    if not re.fullmatch("[a-z0-9_-]+", name):
        raise ValueError("Unsupported vehicle identifier")
    scope = package_scope(key)
    def find(filename, edition=None):
        if not filename or Path(filename).name != filename:
            raise ValueError("Invalid resource name")
        local = str(Path(key).with_name(filename).as_posix())
        def eligible(data):
            return edition is None or data[:4]!=b"RSC7" or data[4:8]==edition
        if local in files and eligible(files[local]):
            return files[local]
        match = [v for k,v in files.items() if Path(k).name==filename
                 and belongs(k, scope) and eligible(v)]
        if len(match)>1 and not all(same(v,match[0]) for v in match):
            raise ValueError("Multiple candidates for "+filename+". Select a single DLC.")
        return match[0] if match else None
    meta = find("vehicles.meta")
    document = xml(meta) if meta else None
    row = next((x for x in document.findall(".//InitDatas/Item")
                if x.findtext("modelName","").strip().lower()==name),None) if document is not None else None
    txd = row.findtext("txdName",name).strip().lower() if row is not None else name
    high = files.get(stem+"_hi.yft", b"")
    parts = {"model.yft":high if high and (files[key][:4]!=b"RSC7" or high[:8] == files[key][:8]) else files[key]}
    dictionaries = [txd,name]
    declared = [txd] if row is not None and row.findtext("txdName","").strip() else []
    available = set()
    if document is not None:
        parents = {item.findtext("child","").strip().lower():item.findtext("parent","").strip().lower()
                   for item in document.findall(".//txdRelationships/Item")}
        current, visited = txd, set()
        while current and current in parents and current not in visited:
            visited.add(current)
            current = parents[current]
            dictionaries.append(current)
            declared.append(current)
        resident = document.findtext("residentTxd","").strip().lower()
        dictionaries.append(resident)
        declared.append(resident)
    dictionaries.append("vehshare")
    # Only associate +hi with the matching declared dictionary, within
    # one source. A same-named map in another DLC is not an upgrade.
    priority = {}
    for texture in dict.fromkeys(filter(None,dictionaries)):
        for suffix in (".ytd", "+hi.ytd"):
            priority.setdefault(texture+suffix,len(priority))
    pairs = {}
    def include(filename, data, group):
        if sum(map(len,parts.values()))+len(data) > TOTAL:
            raise ValueError("Select a smaller GTA V texture library (combined input budget exceeded).")
        slot = str(len(parts))+".ytd"
        parts[slot] = data
        group[filename] = slot
        if filename in priority and filename.endswith("+hi.ytd"):
            owner = group.get(filename.removesuffix("+hi.ytd")+".ytd")
            if owner:
                pairs[slot] = owner

    local_group = {}
    version = struct.pack("<I",5 if parts["model.yft"][4:8]==struct.pack("<I",171) else 13)
    for filename in priority:
        data = find(filename,version)
        if data:
            available.add(filename)
            include(filename, data, local_group)
    # Prefer the selected DLC, then same-edition dictionaries in this package.
    # Do not silently choose between different copies of the same dictionary.
    from itertools import chain
    for source in chain((files,),
                        companion_files(files,scope,priority.keys()-available,version,
                                        TOTAL-sum(map(len,parts.values()))),
                        shared_files()):
        candidates = {}
        group = {}
        for path, data in source.items():
            if not path.endswith(".ytd") or data[:4]!=b"RSC7" or data[4:8]!=version:
                continue
            if source is files and not belongs(path, scope):
                continue
            available.add(Path(path).name)
            if any(same(data,other) for other in parts.values()):
                continue
            candidates.setdefault(Path(path).name,[]).append(data)
        # A declared parent must win over an unrelated alphabetically earlier YTD.
        for filename in sorted(candidates, key=lambda n:(priority.get(n,len(priority)),n)):
            matches = candidates[filename]
            if len(matches)>1 and not all(same(x,matches[0]) for x in matches):
                raise ValueError("Ambiguous shared dictionary "+filename+". Select a narrower resource directory.")
            include(filename, matches[0], group)
            if source is not files and dependencies is not None:
                dependencies.setdefault("externalDictionaries",[]).append(filename)
    handling = find("handling.meta")
    values = {}
    identifier = row.findtext("handlingId","").strip().lower() if row is not None else ""
    matched = False
    if handling and identifier:
        for item in xml(handling).findall("./HandlingData/Item"):
            if item.findtext("handlingName","").strip().lower()==identifier:
                matched = True
                for field in ("fMass","fInitialDriveForce","fBrakeForce","fSteeringLock","fSuspensionRaise",
                              "fDriveBiasFront","nInitialDriveGears","fDriveInertia","fInitialDriveMaxFlatVel"):
                    value = item.find(field)
                    if value is not None:
                        parsed = float(value.get("value"))
                        if np.isfinite(parsed):
                            values[field] = parsed
                break
    if dependencies is not None:
        if pairs:
            dependencies["texturePairs"] = pairs
        dependencies.update(metadata="matched" if row is not None else "replacement-or-incomplete",
                            missingDictionaries=sorted({n+".ytd" for n in declared if n} - available),
                            missingHandling=identifier if identifier and not matched else None)
    return name, parts, row, values


def variations(files, key, name, *, dependencies=None):
    """Keep ordered palette channels. Numeric palette IDs are not RGB values."""
    scope = package_scope(key)
    matches = []
    for path,data in files.items():
        if Path(path).name!="carvariations.meta" or not belongs(path, scope):
            continue
        for item in xml(data).findall(".//variationData/Item"):
            if item.findtext("modelName","").strip().casefold()!=name:
                continue
            colors = []
            for entry in item.findall("colors/Item"):
                values = entry.findtext("indices","").split()
                if values and all(x.isdecimal() and int(x)<=255 for x in values):
                    colors.append(dict(indices=list(map(int,values)),
                                       liveries=[i.get("value") for i in entry.findall("liveries/Item")]))
                    # Optional author annotation. Ordinary variation lists only
                    # specify indices and livery eligibility, not a default.
                    flag = entry.find("isDefault")
                    if flag is not None and (flag.get("value") or flag.text or "").strip().casefold() in ("true", "1"):
                        colors[-1]["isDefault"] = True
            matches.append(colors)
    conflict = any(colors != matches[0] for colors in matches[1:])
    if dependencies is not None:
        dependencies["conflictingVariations"] = conflict
    return matches[0] if matches and not conflict else []


def convert(files, key, destination):
    dependencies = {}
    name, parts, row, handling = resources(files,key,dependencies=dependencies)
    from gta5_reader import read_vehicle
    with tempfile.TemporaryDirectory(dir=Path(destination).parent) as tmp:
        folder = Path(tmp)
        root = read_vehicle(parts,folder,texture_pairs=dependencies.get("texturePairs"))
        colors = variations(files, key, name, dependencies=dependencies)
        info = write_glb(root,folder,destination,name,row,colors,source=(files,key))
        info["sourceDependencies"] = dependencies
        info["sourceHandling"] = handling
        info["resources"] = {n:hashlib.sha256(data).hexdigest() for n,data in parts.items()}
        info["resources"]["base.yft"] = hashlib.sha256(files[key]).hexdigest()
        return info


def number(item, tag):
    return int(item.find(tag).get("value"))


def xyz(item):
    return np.array([float(item.get(k)) for k in "xyz"])


def streams(geom):
    if hasattr(geom,"arrays"):
        return geom.arrays()
    vb = geom.find("VertexBuffer")
    layout = {}
    width = 0
    for field in vb.find("Layout"):
        size = 2 if field.tag.startswith("TexCoord") else 3 if field.tag in ("Position","Normal") else 4
        layout[field.tag] = slice(width,width+size)
        width += size
    values = np.fromstring(vb.findtext("Data"),sep=" ",dtype="<f4").reshape(-1,width)
    faces = np.fromstring(geom.findtext("IndexBuffer/Data"),sep=" ",dtype="<i4").reshape(-1,3)
    if not np.isfinite(values).all() or faces.min()<0 or faces.max()>=len(values):
        raise ValueError("Invalid vertex or index data")
    return {k:values[:,v] for k,v in layout.items()},faces


def repair_normals(pos, indices, normals):
    """Repair only zero-length source normals using area-weighted incident faces."""
    result = normals.copy()
    missing = np.linalg.norm(result,axis=1)<1e-8
    if missing.any():
        faces = indices.reshape(-1,3)
        a,b,c = pos[faces].transpose(1,0,2)
        cross = np.cross(b-a,c-a)
        sums = np.zeros_like(result)
        for column in faces.T:
            np.add.at(sums,column,cross)
        result[missing] = sums[missing]
        # Coincident vertices or opposite faces can cancel out.
        for i in np.flatnonzero(np.linalg.norm(result,axis=1)<1e-8):
            local = cross[(faces==i).any(axis=1)]
            result[i] = local[np.argmax(np.linalg.norm(local,axis=1))]
    lengths = np.linalg.norm(result,axis=1,keepdims=True)
    if np.any(lengths<1e-12):
        raise ValueError("Cannot infer normals from degenerate triangles")
    return result/lengths


# GTA V vehicle_lightsemissive stores the light function in Colour0 alpha.
# Do not interpret that byte as opacity, a material index or a GTA VI joint.
def lamp_channels(attrs, faces):
    if "Colour0" not in attrs:
        return np.zeros(len(faces), dtype=int)
    ids = attrs["Colour0"][faces,3]
    # The low byte is packed alongside the rigid owner below. A fractional,
    # non-finite or out-of-range Float32 ID must never change that owner.
    first = ids[:,0]
    valid = ((ids == first[:,None]).all(1) & np.isfinite(first) &
             (first >= 0) & (first <= 255) & (first == np.trunc(first)))
    return np.where(valid, first, 0).astype(np.uint8)


def lamp_role(channel, front):
    from source_lamps import gta5_lamp_role
    role = gta5_lamp_role(channel,front)
    return {"low":"headlight","tail":"taillight","brake":"brakelight"}.get(role,role)


def lamp_sections(channel, pos, used, indices):
    """Split only when the same directional channel reaches both ends.

    Keep an entire connected lens intact across the axle plane. Adjacent
    triangles and all their UV and colour streams must stay together.
    Final placement uses the oriented vehicle bounds in vehicle_lighting.
    """
    front, rear = lamp_role(channel, True), lamp_role(channel, False)
    z = pos[:, 2]
    if front == rear or z.max() < 0 or z.min() >= 0:
        yield used, pos, indices, front if z.max() < 0 else rear
        return
    from vehicle_lighting import islands
    forward = np.zeros(len(used), dtype=bool)
    for ids in islands(indices).values():
        depth = z[ids]
        forward[ids] = depth.min() + depth.max() < 0
    triangles = indices.reshape(-1, 3)
    for mask, role in ((forward, front), (~forward, rear)):
        faces = triangles[mask[triangles[:, 0]]]
        if len(faces):
            keep, inverse = np.unique(faces.ravel(), return_inverse=True)
            yield used[keep], pos[keep], inverse, role


def unmapped_lamp(material):
    """Make a local untextured variant without guessing which UVs were intended."""
    from copy import deepcopy
    mat = deepcopy(material)
    extra = mat["extras"]
    for owner, target, key in ((mat["pbrMetallicRoughness"], "baseColorTexture", "diffusesampler"),
                               (mat, "normalTexture", "bumpsampler"),
                               (mat, "emissiveTexture", "diffusesampler")):
        ref = owner.pop(target, None)
        if ref is None:
            continue
        extra["samplerBindings"][key].update(status="retained", textureIndex=ref["index"],
                                              reason="No primary UVs on this surface")
        if target == "emissiveTexture":
            # Never light up the entire housing if the emission mask cannot be sampled.
            extra["unmappedEmission"] = mat["emissiveFactor"]
            mat["emissiveFactor"] = [0., 0., 0.]
    return mat


def wheel_instances(names, groups, discs, row):
    """Resolve empty fragment children without replacing authored axle designs."""
    corners = {n[-2:]:i for i,n in enumerate(names) if re.fullmatch("wheel_[lr][fr]",n)}
    authored = {c:i for c,i in corners.items() if groups.get(i)}
    result = {}
    for corner,target in corners.items():
        if corner in authored:
            continue
        opposite = ("l" if corner[0]=="r" else "r")+corner[1]
        if opposite in authored:
            result[target] = authored[opposite]
        elif len(authored)==1 and len(corners)==4 and row is not None:
            source = next(iter(authored.values()))
            scales = [row.find(k) for k in ("wheelScale","wheelScaleRear")]
            if any(v is None or not v.get("value") for v in scales):
                continue
            front,rear = (float(v.get("value")) for v in scales)
            if (front == rear and 0 < front < np.inf and source in discs and target in discs
                    and np.all(discs[source]>0)
                    # Disc widths are serialized at different decimal precision.
                    and np.max(np.round(np.abs(discs[source]-discs[target]), 8)) <= .001):
                result[target] = source
    return result


def source_surface(shader, material, paint, glass):
    from source_lamps import signal_shader
    params = {i.get("name"):dict(i.attrib) for i in shader.findall("Parameters/Item")
              if i.get("type")=="Vector" and i.get("name")}
    pbr = material["pbrMetallicRoughness"]
    factor = shader.find("Parameters/Item[@name='matDiffuseColor']")
    if factor is not None and not signal_shader(shader.findtext("Name","")):
        tint = xyz(factor)
        if np.all((0<=tint)&(tint<=1)):
            pbr["baseColorFactor"] = [*tint.tolist(),pbr.get("baseColorFactor",[1]*4)[3]]
        elif paint:
            # Encoded channel selectors must never be treated as HDR RGB.
            material["extras"]["paintSelector"] = dict(factor.attrib)
    material["extras"]["vectors"] = params
    falloff = params.get("specularFalloffMult",{}).get("x")
    if falloff is not None and "emissive" not in shader.findtext("Name","").lower():
        power = float(falloff)
        if np.isfinite(power) and power>0:
            # Approximate Blinn exponent -> microfacet alpha -> glTF roughness.
            pbr["roughnessFactor"] = (2/(power+2))**.25


class TextureLookup:
    """Resolve texture names without making a hash collision a texture assignment."""
    def __init__(self, folder):
        from native_materials import parameter_hash
        self.requests = defaultdict(set)
        self.files = defaultdict(set)
        self.aliases = defaultdict(set)
        manifest = json.loads((folder/"textures.json").read_text(encoding="utf-8"))
        for raw, path in manifest.items():
            name = raw.strip().lower()
            if not name:
                continue
            self.files[name].add(path)
            stem = name.removesuffix(".dds")
            self.aliases[stem].add(name)
            if name.isascii():
                # Some dictionaries retain the .dds suffix while the shader hashes the stem.
                for token in {name,stem}:
                    self.aliases[f"hash_{parameter_hash(token):08x}"].add(name)
        # New readers record selected and shadowed dictionaries. Older readers
        # only expose the winning name, so leave ownership unknown for them.
        sources = folder/"textureSources.json"
        self.sources = ({k.strip().lower():v for k,v in json.loads(sources.read_text(encoding="utf-8")).items()}
                        if sources.is_file() else {})

    def register_requests(self, samplers):
        """Check reverse dictionary matches against the whole drawable before binding."""
        from native_materials import parameter_hash
        for key in (*self.files, *samplers):
            stem = key.removesuffix(".dds")
            if not stem or stem.startswith("hash_") or not stem.isascii() or "/" in stem or "\\" in stem:
                continue
            for token in (stem, stem+".dds"):
                self.requests[f"hash_{parameter_hash(token):08x}"].add(stem)

    def lookup(self, key):
        if not key:
            return {"status":"unassigned"}
        candidates = {key} if key in self.files else self.aliases.get(key.removesuffix(".dds"),set())
        if not candidates and self.requests:
            from native_materials import parameter_hash
            stem = key.removesuffix(".dds")
            if stem.isascii() and not stem.startswith("hash_"):
                candidates = set()
                for token in (stem, stem+".dds"):
                    alias = f"hash_{parameter_hash(token):08x}"
                    matches = self.files.keys() & {alias, alias+".dds"}
                    if not matches or stem not in self.requests.get(alias, ()):
                        continue
                    if self.requests[alias] != {stem}:
                        return {"status":"ambiguous","candidates":sorted(self.requests[alias])}
                    candidates.update(matches)
        if not candidates:
            return {"status":"missing"}
        if len(candidates)!=1:
            return {"status":"ambiguous","candidates":sorted(candidates)}
        name, = candidates
        sources = self.sources.get(name,[])
        result = {"status":"unused","texture":name}
        if sources:
            result["dictionary"] = sources[0]
            if len(sources)>1:
                result["shadowed"] = sources[1:]
        if len(self.files[name])!=1 or (sources and sources.count(sources[0])>1):
            result["status"] = "ambiguous"
        return result


def sampler_key(name):
    """Normalize legacy, enhanced and older hashed project references."""
    from gta5_reader import NAMES
    key = name.strip().lower()
    if re.fullmatch("hash_[0-9a-f]{8}", key):
        key = NAMES.get(int(key[5:],16),key).lower()
    aliases = {"diffusetex":"diffusesampler","bumptex":"bumpsampler",
               "speculartex":"specsampler","detailtex":"detailsampler",
               "diffusetex2":"diffusesampler2","bumptex2":"bumpsampler2",
               "speculartex2":"specsampler2"}
    return aliases.get(key,key)


def source_samplers(shader):
    samplers = {}
    for item in shader.findall("Parameters/Item"):
        if item.get("type")!="Texture":
            continue
        key = sampler_key(item.get("name",""))
        value = item.findtext("Name","").strip().lower()
        if value and samplers.get(key) and value!=samplers[key]:
            raise ValueError("Conflicting GTA V texture references for "+key)
        samplers[key] = value or samplers.get(key,"")
    return samplers


def detail_normal_limit(extra, image_path, has_frame):
    """Only the primary, unmasked UV0 detail sample fits the shared normal slot."""
    from PIL import ImageStat
    if any(extra["samplers"].get(k) for k in ("bumpsampler","bumpsampler2","bumptex2")):
        return "Preserving the separate bump sampler"
    if not has_frame:
        return "Missing normal or UV0 on a primitive"
    # A detail map uses UV0 * detailSettings.zw and specular alpha.
    # A single glTF normalTexture cannot express independent tiling or layering.
    settings = extra["vectors"].get("detailSettings",{})
    try:
        strength,u,v = (float(settings[key]) for key in "yzw")
    except (KeyError,ValueError):
        return "No verified detail settings"
    if not np.isfinite(strength) or strength<=0 or (u,v)!=(1.,1.):
        return "Disabled detail or independent texture scale"
    if "specularTexture" not in extra:
        return "Missing specular alpha mask"
    bindings = extra["samplerBindings"]
    with Image.open(image_path(bindings["specsampler"])) as image:
        if image.convert("RGBA").getextrema()[3]!=(255,255):
            return "Detail uses a specular alpha mask"
    with Image.open(image_path(bindings["detailsampler"])) as image:
        rgba = image.convert("RGBA")
        r,g,_,alpha = rgba.getextrema()
        if r[0]==r[1] and g[0]==g[1]:
            return "Constant detail normal"
        if alpha!=(255,255) or ImageStat.Stat(rgba.getchannel("B")).mean[0]<128:
            return "Unverified RGB detail normal encoding"
    return None


def write_glb(root, folder, destination, name, row=None, colors=None, *, source=None):
    import gta5_livery_source as liveries
    from scene_output import SceneOutput
    from source_lamps import signal_shader
    output = SceneOutput()
    doc, view, accessor = output.doc, output.view, output.accessor
    indicator = _indicator_hints(source[0], package_scope(source[1])).get(name) if source else None

    textures = TextureLookup(folder)
    cache = {}

    def image_path(binding):
        path, = textures.files[binding["texture"]]
        return folder/path

    def image_ref(path, key, *, overlay=False):
        if key not in cache:
            tick("Encoding vehicle textures")
            with Image.open(path) as image:
                if image.width*image.height*12 > available():
                    raise ValueError("Not enough memory to encode a source texture. Close other apps and retry.")
                rgba = image.convert("RGBA")
                if overlay and not rgba.getchannel("A").getbbox():
                    return None
                buf = io.BytesIO()
                rgba.save(buf,"PNG",compress_level=1)
            cache[key] = len(doc["images"])
            doc["images"].append(dict(bufferView=view(buf.getbuffer()),mimeType="image/png"))
            doc["textures"].append(dict(source=cache[key]))
        return dict(index=cache[key])

    def texture(binding):
        if not binding or binding["status"]!="unused":
            return None
        binding["status"] = "bound"
        return image_ref(image_path(binding), binding["texture"])

    variants = {}
    def variant(index, role, attributes):
        base = doc["materials"][index]
        missing = ("TEXCOORD_0" not in attributes and "emissiveFactor" in base and
                   ("emissiveTexture" in base or "normalTexture" in base
                    or "baseColorTexture" in base.get("pbrMetallicRoughness", {})))
        if not role and not missing:
            return index
        key = index, role, missing
        if key in variants:
            return variants[key]
        mat = unmapped_lamp(base) if missing else dict(base)
        if role:
            mat["name"] += f" {role} {index}"
        if missing:
            mat["name"] += " (no UV0)"
        variants[key] = len(doc["materials"])
        doc["materials"].append(mat)
        return variants[key]

    d = root.find("Drawable")
    shaders = list(d.find("ShaderGroup/Shaders"))
    base_shader_count = len(shaders)
    bones = list(d.find("Skeleton/Bones"))
    names = [b.findtext("Name","") for b in bones]
    notices, layers, links = [], [], []
    unmapped, linked, attached = {}, {}, {}
    carrier = any(liveries.is_layer(s.findtext("Name","").lower(),source_samplers(s)) for s in shaders)
    if carrier and source:
        layers, links = liveries.kit_layers(*source, name, folder, textures, image_ref, notices)
    for model, bone, choices, draw, materials, digest in links:
        if names.count(bone) != 1:
            notices.append(f"{model}: No unique attachment joint {bone}.")
            continue
        attached.update({i:model for i in range(len(shaders),len(shaders)+len(materials))})
        linked[draw] = dict(joint=names.index(bone), offset=len(shaders), choices=choices, sourceHash=digest)
        shaders.extend(materials)
    inputs = [source_samplers(shader) for shader in shaders]
    textures.register_requests(name for samplers in inputs for name in samplers.values())
    for slot,shader in enumerate(shaders):
        kind = shader.findtext("Name","").strip().lower()
        samplers = inputs[slot]
        bindings = {key:textures.lookup(value) for key,value in samplers.items()}
        diffuse = samplers.get("diffusesampler","")
        paint = "paint" in kind
        glass = "vehglass" in kind
        pbr = dict(metallicFactor=.55 if paint else 0.,roughnessFactor=.2 if paint or glass else .65)
        material = dict(name=kind+" "+diffuse,pbrMetallicRoughness=pbr,
                        extras=dict(sourceShader=kind,sourceShaderIndex=slot,samplers=samplers,
                                    samplerBindings=bindings))
        if slot in attached:
            material["name"] += f" · {attached[slot]} [{slot}]"
            material["extras"]["gta5LinkedModel"] = attached[slot]
        diffuse_binding = bindings.get("diffusesampler")
        spec_binding = bindings.get("specsampler")
        # A hashed alias and a string can identify the same dictionary entry.
        # The sampler relationship matters, not a substring in an artist's
        # texture name. Never treat a cyan control map as a vehicle tint.
        mask_only = (paint and diffuse_binding and spec_binding
                     and diffuse_binding.get("status")==spec_binding.get("status")=="unused"
                     and diffuse_binding["texture"]==spec_binding["texture"])
        if mask_only:
            diffuse_binding.update(status="shared",target="specsampler",
                                   reason="A shared paint mask does not set the body colour.")
        tex = None if mask_only else texture(diffuse_binding)
        if tex:
            pbr["baseColorTexture"] = tex
        if glass:
            material["alphaMode"]="BLEND"
            # Neutral fallback opacity for an opaque lens texture. Preserve
            # authored transparency when the source carries an alpha channel.
            opacity = .32
            if tex:
                with Image.open(image_path(diffuse_binding)) as image:
                    if image.convert("RGBA").getextrema()[3][0] < 255:
                        opacity = 1.
            pbr["baseColorFactor"]=[1.,1.,1.,opacity]
        source_surface(shader,material,paint,glass)
        if paint:
            # Keep the linear source map for inspection and any detail alpha.
            # It is neither a base colour nor a glTF metallic/roughness map.
            specular = texture(spec_binding)
            if specular:
                material["extras"]["specularTexture"] = specular
                spec_binding.update(status="retained",textureIndex=specular["index"],
                                    reason="Kept as linear paint data. No verified direct PBR channel mapping.")
        elif not (glass or "emissive" in kind):
            specular = texture(spec_binding)
            if specular:
                # The RGB specular map is linear. It is not a glTF metallic map.
                material["extras"]["specularTexture"] = specular
        if signal_shader(kind):
            factor = shader.find("Parameters/Item[@name='matDiffuseColor']")
            tint = xyz(factor) if factor is not None else np.ones(3)
            # HDR control values are not normalized diffuse colour factors.
            material["emissiveFactor"] = (tint if np.all((0<=tint)&(tint<=1)) and tint.any()
                                           else np.ones(3)).tolist()
            # The source diffuse color participates in both reflected and emitted light.
            # Keep its normalized factor and the source emission multiplier separately.
            pbr["baseColorFactor"] = [*material["emissiveFactor"],1.]
            multiplier = shader.find("Parameters/Item[@name='emissiveMultiplier']")
            if multiplier is not None:
                strength = float(multiplier.get("x", "1"))
                if np.isfinite(strength) and 0 <= strength <= 100:
                    material["extensions"] = {"KHR_materials_emissive_strength":{"emissiveStrength":strength}}
            if tex:
                material["emissiveTexture"]=tex
        bump = texture(bindings.get("bumpsampler"))
        if bump:
            material["normalTexture"]=bump
        doc["materials"].append(material)

    tags = {number(b,"Tag"):i for i,b in enumerate(bones)}
    from vehicle_scene import affine
    matrices = []
    for i,b in enumerate(bones):
        q = [float(b.find("Rotation").get(k)) for k in "xyzw"]
        matrix = np.eye(4)
        matrix[:3,:4] = np.asarray(affine(dict(rotation=q,translation=xyz(b.find("Translation")).tolist(),
                                                scale=xyz(b.find("Scale")).tolist())))[:3,:4]
        parent = number(b,"ParentIndex")
        matrices.append(matrices[parent]@matrix if parent>=0 else matrix)
    groups = defaultdict(list)
    children = root.findall("Physics/LOD1/Children/Item")
    bounds = root.findall("Physics/LOD1/Archetype/Bounds/Children/Item")
    discs = {}
    for ci,child in enumerate(children):
        joint = tags.get(number(child,"BoneTag"))
        if joint is None:
            continue
        drawer = child.find("Drawable")
        if drawer is not None and any(drawer.find("DrawableModels"+level+"/Item") is not None
                                      for level in ("High","Medium","Low","VeryLow")):
            groups[joint].append(drawer)
        if len(bounds)==len(children) and bounds[ci].get("type")=="Disc":
            lo,hi = bounds[ci].find("BoxMin"),bounds[ci].find("BoxMax")
            if lo is not None and hi is not None:
                discs[joint] = xyz(hi)-xyz(lo)
    instances = wheel_instances(names,groups,discs,row)
    for target,source in instances.items():
        groups[target] = groups[source]
    parts = defaultdict(list)
    axis = np.array([[1,0,0],[0,0,1],[0,-1,0]])
    joints = [(None,[d]),*groups.items()]
    joints.extend((each["joint"],[draw]) for draw,each in linked.items())
    linked_parts, references = defaultdict(list), defaultdict(list)
    for joint,drawers in joints:
        for drawer in drawers:
            # Select by emitted geometry. A higher empty shell or a list of
            # zero-area faces must not hide a lower, valid child drawable.
            for tier in ("High","Medium","Low","VeryLow"):
                emitted = False
                for model in drawer.findall("DrawableModels"+tier+"/Item"):
                    for geom in model.findall("Geometries/Item"):
                        attrs,faces = streams(geom)
                        if joint is None and "BlendWeights" in attrs:
                            palette = np.fromstring(geom.findtext("BoneIDs",""),sep=",",dtype=int)
                            weights = attrs["BlendWeights"]
                            ids = attrs["BlendIndices"][np.arange(len(weights)),weights.argmax(1)].astype(int)
                            if len(palette):
                                if ids.min() < 0 or ids.max() >= len(palette):
                                    raise ValueError("Invalid local vehicle joint index.")
                                ids = palette[ids]
                            tri = ids[faces]
                            owners = np.where(tri[:,1]==tri[:,2],tri[:,1],tri[:,0])
                        else:
                            owners = np.full(len(faces),joint if joint is not None else number(model,"BoneIndex"))
                        if owners.min() < 0 or owners.max() >= len(bones):
                            raise ValueError("Invalid vehicle joint reference.")
                        shader_index = number(geom,"ShaderIndex")
                        if drawer in linked:
                            shader_index += linked[drawer]["offset"]
                        elif not 0 <= shader_index < base_shader_count:
                            raise ValueError("Invalid YFT shader reference")
                        if not 0<=shader_index<len(shaders):
                            raise ValueError("Invalid YFT shader reference")
                        mat = doc["materials"][shader_index]
                        channels = lamp_channels(attrs,faces) if "emissiveFactor" in mat else np.zeros(len(faces),int)
                        pairs = owners.astype(np.int64)*256 + channels
                        for pair in np.unique(pairs):
                            owner, channel = divmod(int(pair),256)
                            used,idx = np.unique(faces[pairs==pair].ravel(),return_inverse=True)
                            transform = matrices[owner] if joint is not None or not number(model,"HasSkin") else np.eye(4)
                            if drawer in linked:
                                transform = liveries.attachment_matrix(transform, attrs["Position"][used],
                                                                       references.get(owner), axis)
                            linear = axis@transform[:3,:3]
                            if joint in instances:
                                source = instances[joint]
                                if names[source][-2]!=names[joint][-2]:
                                    from wheel_instancing import opposite_frame
                                    linear = opposite_frame(axis@matrices[source][:3,:3],linear)
                            pos = attrs["Position"][used]@linear.T+axis@transform[:3,3]
                            if np.linalg.det(linear)<0:
                                idx = idx.reshape(-1,3)[:,::-1].ravel()
                            triangles = idx.reshape(-1,3)
                            a,b,c = pos[triangles].transpose(1,0,2)
                            valid = np.linalg.norm(np.cross(b-a,c-a),axis=1)>1e-12
                            if not valid.any():
                                continue
                            if not valid.all():
                                keep,idx = np.unique(triangles[valid].ravel(),return_inverse=True)
                                used,pos = used[keep],pos[keep]
                            for used, pos, idx, role in lamp_sections(channel, pos, used, idx):
                                emitted = True
                                out = {"POSITION":accessor(pos,"VEC3")}
                                if "Normal" in attrs:
                                    normals = attrs["Normal"][used]@np.linalg.inv(linear)
                                    normals = repair_normals(pos,idx,normals)
                                    out["NORMAL"]=accessor(normals,"VEC3")
                                for n in range(8):
                                    if "TexCoord"+str(n) in attrs:
                                        out[f"TEXCOORD_{n}"]=accessor(attrs["TexCoord"+str(n)][used],"VEC2")
                                # GTA colours carry masks and light IDs, not glTF diffuse multipliers.
                                for semantic in ("Colour0","Colour1"):
                                    if semantic in attrs:
                                        out["_GTA5_"+semantic.upper()]=accessor(attrs[semantic][used],"VEC4")
                                prim = dict(attributes=out, indices=accessor(idx,"SCALAR",True),
                                            extras={"gta5LightChannel":channel} if channel else {},
                                            material=variant(shader_index, role, out))
                                if drawer in linked:
                                    info = linked[drawer]
                                    prim["extras"].update(gta5LiveryChoices=info["choices"], sourceHash=info["sourceHash"])
                                    linked_parts[int(owner)].append(prim)
                                else:
                                    parts[int(owner)].append(prim)
                                    if linked:
                                        references[int(owner)].append(pos)
                                    if (carrier and "baseColorTexture" in mat["pbrMetallicRoughness"]
                                            and "TexCoord1" in attrs and liveries.is_layer(
                                                mat["extras"]["sourceShader"], mat["extras"]["samplers"])):
                                        # Unassigned UVs can be stored as float subnormals.
                                        uv = attrs["TexCoord1"][used]
                                        tri = idx.reshape(-1,3)
                                        bare = np.all(np.abs(uv[tri]) < np.finfo(np.float32).tiny,axis=(1,2))
                                        if bare.any():
                                            unmapped[id(prim)] = (tri,bare)
                if emitted:
                    break
    for i,b in enumerate(bones):
        node = dict(name=names[i],extras=dict(sourceJoint=number(b,"Tag"),pivot=(axis@matrices[i][:3,3]).tolist()))
        node["extras"]["bindMatrix"] = matrices[i][:3].tolist()
        if i in instances:
            node["extras"]["wheelInstanceOf"] = names[instances[i]]
            node["extras"]["wheelInstanceBasis"] = "proper"
        if i in discs:
            node["extras"]["discDimensions"] = discs[i].tolist()
        if parts[i]:
            node["mesh"]=len(doc["meshes"])
            doc["meshes"].append(dict(name=names[i],primitives=parts[i]))
        doc["nodes"].append(node)
        parent = number(b,"ParentIndex")
        if parent<0:
            doc["scenes"][0]["nodes"].append(i)
        else:
            doc["nodes"][parent].setdefault("children",[]).append(i)
    base_slots = sorted({p["material"] for mesh in doc["meshes"] for p in mesh["primitives"]})
    base_counts = [len(mesh["primitives"]) for mesh in doc["meshes"]]
    if linked_parts:
        liveries.attach(doc, linked_parts, layers)
    used_slots = base_slots + sorted({p["material"] for ps in linked_parts.values() for p in ps}-set(base_slots))
    remap = {slot:i for i,slot in enumerate(used_slots)}
    doc["materials"] = [doc["materials"][slot] for slot in used_slots]
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            primitive["material"] = remap[primitive["material"]]
    no_frame = {p["material"] for mesh in doc["meshes"] for p in mesh["primitives"]
                if not {"NORMAL","TEXCOORD_0"} <= p["attributes"].keys()}
    for slot,material in enumerate(doc["materials"]):
        extra = material["extras"]
        if extra["sourceShader"] not in ("vehicle_detail","vehicle_detail2"):
            continue
        detail = extra["samplerBindings"].get("detailsampler")
        ref = texture(detail)
        if ref is None:
            continue
        detail["textureIndex"] = ref["index"]
        reason = detail_normal_limit(extra,image_path,slot not in no_frame)
        if reason:
            # Keep the source image for editing even when it cannot be layered.
            detail.update(status="retained",reason=reason)
        else:
            material["normalTexture"] = ref
            detail.update(target="normalTexture",
                          approximation="Primary UV0 normal only. Secondary frequency and detail blending are not reproduced.")
    if carrier:
        available_uv = {p["material"] for mesh in doc["meshes"] for p in mesh["primitives"]
                        if "TEXCOORD_1" in p["attributes"]}
        for slot, material in enumerate(doc["materials"]):
            extra = material["extras"]
            samplers = extra["samplers"]
            if not liveries.is_layer(extra["sourceShader"],samplers):
                continue
            if slot not in available_uv:
                notices.append(f"Material {slot}: Paint graphics have no secondary UVs.")
                continue
            opts = layers or liveries.dictionary_layers(
                samplers["diffusesampler2"], textures, folder, image_ref,
                row is not None and "FLAG_HAS_LIVERY" in row.findtext("flags","").split())
            if opts:
                extra["liveries"] = opts
            else:
                notices.append(f"Material {slot}: Missing or transparent paint overlay.")
    split = liveries.split_unmapped(doc, output, unmapped)
    for material in doc["materials"]:
        extra = material["extras"]
        for key,binding in extra["samplerBindings"].items():
            if key not in ("diffusesampler2","specsampler2","bumpsampler2"):
                continue
            ref = texture(binding)
            if ref:
                binding.update(status="retained", textureIndex=ref["index"])
    for field in ("textures","images"):
        if not doc[field]:
            del doc[field]
    if any("KHR_materials_emissive_strength" in m.get("extensions",{}) for m in doc["materials"]):
        doc["extensionsUsed"] = ["KHR_materials_emissive_strength"]
    # Report active materials only, after geometry filtering and lamp splitting.
    issues = defaultdict(set)
    for material in doc["materials"]:
        extra = material["extras"]
        for key,binding in extra["samplerBindings"].items():
            if key in ("diffusesampler","specsampler","bumpsampler","detailsampler"):
                issues[binding["status"]].add(extra["samplers"][key])
    doc["extras"] = dict(sourceModel=name,sourceLightingVersion=1,
                         missingTextures=sorted(issues["missing"]),ambiguousTextures=sorted(issues["ambiguous"]))
    doc["extras"]["colorVariations"] = colors or []
    if indicator is not None:
        color, intensity = indicator
        doc["extras"]["sourceIndicator"] = {"color": list(color)}
        if intensity is not None:
            doc["extras"]["sourceIndicator"]["intensity"] = intensity
    from gta5_paint import resolve_paint
    from gta5_surface import resolve_neutral_albedo
    resolve_paint(doc, importing=True)
    if carrier:
        meta = doc["extras"]
        meta["sourceLiveryVersion"] = 1
        if notices:
            meta["liveryWarnings"] = notices
        options = next((m["extras"]["liveries"] for m in doc["materials"] if m["extras"].get("liveries")), [])
        if options:
            meta["defaultLivery"] = liveries.default_livery(options, meta)
        if linked_parts or split:
            meta["liveryLinks"] = dict(baseMaterials=len(base_slots),baseMeshes=len(base_counts),
                                       baseCounts=base_counts)
    for material in doc["materials"]:
        resolve_neutral_albedo(material)
    doc["extras"]["resolvedPaint"] = [m["extras"]["resolvedPaint"] for m in doc["materials"]
                                       if "resolvedPaint" in m["extras"]]
    doc["extras"]["sourceLights"] = [{field.tag:dict(field.attrib) for field in light}
                                      for light in root.findall("Lights/Item")]
    doc["extras"]["sourceLODs"] = {level:len(root.findall(".//DrawableModels"+level+"/Item"))
                                    for level in ("High","Medium","Low","VeryLow")}
    doc["extras"]["collisionBounds"] = [dict(type=item.get("type"),boneTag=number(child,"BoneTag"),
        minimum=xyz(item.find("BoxMin")).tolist(),maximum=xyz(item.find("BoxMax")).tolist())
        for child,item in zip(children,bounds) if len(children)==len(bounds)
        and item.find("BoxMin") is not None and item.find("BoxMax") is not None]
    if row is not None:
        doc["extras"]["vehicle"]={x.tag:x.text for x in row if x.tag in
                                  ("vehicleMakeName","gameName","handlingId","vehicleClass","audioNameHash")}
        # The vehicle-level packed field is source metadata. Its alpha is not
        # glass opacity and it does not identify a window modification slot.
        fields = row.findall("diffuseTint")
        if len(fields) == 1:
            packed = (fields[0].get("value") or fields[0].text or "").strip()
            if re.fullmatch(r"0[xX][0-9a-fA-F]{8}", packed):
                doc["extras"]["vehicle"]["diffuseTint"] = packed
    output.write(destination)
    return doc["extras"]


def make_project(glb, info):
    import project
    from fit_scene import auto_fit
    from import_rules import apply_verified
    doc, data = project.read_geometry_source(glb)
    model = info["sourceModel"]
    p = project.new(glb,document=doc,source_model=model)
    meta = info.get("vehicle", {})
    p.update(name=meta.get("gameName") or model,
             manufacturer=meta.get("vehicleMakeName") or "", gta5=info)
    if p["manufacturer"].casefold()==model.casefold():
        p["manufacturer"]=""
    p["modelName"]=p["name"]
    from startup_family import VEHICLE_CLASSES
    category = meta.get("vehicleClass","").removeprefix("VC_")
    category = {"SPORTS":"SPORT","SPORTS_CLASSIC":"SPORT_CLASSIC"}.get(category,category)
    if category in VEHICLE_CLASSES:
        p["fit"]["vehicle_class"]=category
        p["category"]=category.title()
    cfg = p["config"]
    cfg.update(auto_fit(doc,data,cfg) or {})
    apply_verified(p,doc,data)
    pivots = {n["name"][-2:]:dict(node=n["name"],point=n["extras"]["pivot"])
              for n in doc["nodes"] if re.fullmatch("wheel_[lr][fr]",n["name"])
              and ("mesh" in n or n["name"][-2:] in getattr(doc,"_recovered_wheels",{}))}
    if len(pivots)==4:
        from wheel_topology import source_extra
        mode = "native" if any(source_extra(n.get("name")) for n in doc["nodes"]) else "imported"
        cfg.update(wheels=pivots,wheel_source=mode,anchor_only=[],wheel_meshes=[])
    for n in doc["nodes"]:
        if n["name"] in ("seat_dside_f","seat_pside_f"):
            pivot = n["extras"]["pivot"]
            side = "left" if pivot[0]<0 else "right"
            cfg.setdefault("seat_preview",{})[side] = dict(position=pivot,yaw=0,confidence="Source seat joint")
    p["fit"]["private_handling_info"]=True
    from handling_catalog import FIELDS
    mass = info.get("sourceHandling",{}).get("fMass")
    low, high = FIELDS["fMass"][-2:]
    if mass is not None and low <= mass <= high:
        p["fit"]["handling_overrides"] = {"fMass":mass}
    return p
