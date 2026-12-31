"""Compile glTF TRIANGLES primitives to native position, shading, and index buffers.

The output is the geometry payload for a drawable layout writer. Joint bindings,
shader descriptors and fragment ownership remain with that writer.
"""
import argparse
import json
import os
from pathlib import Path
import struct
from urllib.parse import unquote, urlsplit
from tempfile import TemporaryDirectory

from meshlet_buffer import encode_meshlets
from geometry_sections import place_buffer, place_model
from resource_layout import Address, Section
from position_buffer import encode_positions
from vertex_attributes import encode_shading_streams


MAX_GEOMETRY_BYTES = 1 << 30


def read_limited(path, limit, label):
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if size > limit:
            raise ValueError(f"{label} exceeds {limit >> 20} MiB")
        data = stream.read(size + 1)
    if len(data) != size:
        raise ValueError(f"{label} changed while reading. Save it before retrying.")
    return data


def read_glb(path):
    blob = read_limited(path, MAX_GEOMETRY_BYTES, "GLB")
    if len(blob) < 28 or struct.unpack_from("<4sII", blob) != (b"glTF", 2, len(blob)):
        raise ValueError("invalid GLB 2.0 header")
    size, tag = struct.unpack_from("<I4s", blob, 12)
    at = 20 + size
    if tag != b"JSON" or size % 4 or at + 8 > len(blob):
        raise ValueError("invalid JSON chunk")
    doc = json.loads(blob[20:at])
    size, tag = struct.unpack_from("<I4s", blob, at)
    if tag != b"BIN\0" or size % 4 or at + 8 + size != len(blob):
        raise ValueError("expected one binary chunk")
    buffers = doc["buffers"]
    if len(buffers) != 1 or "uri" in buffers[0]:
        raise ValueError("expected a single embedded buffer")
    declared = buffers[0]["byteLength"]
    if not 0 <= size - declared <= 3:
        raise ValueError("invalid declared buffer size")
    return doc, memoryview(blob)[at + 8:at + 8 + declared]


class GeometryDocument(dict):
    """Private transient analysis stays out of project, copy and export data."""
    def __getstate__(self):
        return {}


def read_geometry_source(path):
    doc, data = _read_source(path)
    if len(doc.get("nodes", [])) > 100000 or len(doc.get("accessors", [])) > 200000:
        raise ValueError("Source exceeds 100,000 nodes or 200,000 accessors. Simplify the model before import.")
    validate_links(doc)
    from gta5_paint import resolve_paint
    resolve_paint(doc)
    from gta5_surface import resolve_surfaces
    resolve_surfaces(doc)
    # Provide repeatable project references without editing the source asset.
    reserved = {node.get("name") for node in doc.get("nodes", [])}
    seen = set()
    for i, node in enumerate(doc.get("nodes", [])):
        name = node.get("name", "")
        if not name.strip() or name in seen:
            key = f"{name or 'node'}__vf_{i}"
            while key in reserved:
                key += "_"
            node["name"] = key
            reserved.add(key)
        seen.add(node["name"])
    skipped = 0
    for mesh in doc.get("meshes", []):
        primitives = mesh["primitives"]
        # Keep project selectors tied to original glTF primitive indices.
        mesh.pop("_source_primitives", None)
        indices = [i for i,p in enumerate(primitives) if p.get("mode", 4) not in (0, 1, 2, 3)]
        if len(indices) != len(primitives):
            skipped += len(primitives) - len(indices)
            mesh["_source_primitives"] = indices
            mesh["primitives"] = [primitives[i] for i in indices]
    if skipped:
        if not any(m["primitives"] for m in doc["meshes"]):
            raise ValueError("No vehicle surfaces found. Export a triangle mesh.")
        doc["_skipped_guides"] = skipped
    from gta5_surface import local_surface_swatches, window_trim_swatches
    result = GeometryDocument(doc)
    from wheel_instancing import materialize
    data = materialize(result,data)
    result._trim_swatches = window_trim_swatches(result,data)
    result._surface_swatches = local_surface_swatches(result,data)
    from source_livery import decal_masks
    result._decal_masks = decal_masks(result, data)
    return result, data


def validate_links(doc):
    """Reject dangling references before Python can interpret a negative index."""
    def require(group, index, where):
        if type(index) is not int or not 0 <= index < len(doc.get(group, [])):
            raise ValueError(f"{where}: invalid {group} index {index!r}. Re-export with linked resources.")
    for i,node in enumerate(doc.get("nodes",[])):
        if "mesh" in node:require("meshes",node["mesh"],f"Node {i}")
        for child in node.get("children",[]):require("nodes",child,f"Node {i}")
    for scene in doc.get("scenes",[]):
        for root in scene.get("nodes",[]):require("nodes",root,"Scene")
    if "scene" in doc:require("scenes",doc["scene"],"Default scene")
    # Resolve links before any preview, material or component code indexes a list.
    for i, texture in enumerate(doc.get("textures", [])):
        if "source" in texture:
            require("images", texture["source"], f"Texture {i}")
        if "sampler" in texture:
            require("samplers", texture["sampler"], f"Texture {i}")
    for i, material in enumerate(doc.get("materials", [])):
        for group in (material, material.get("pbrMetallicRoughness", {})):
            for name, ref in group.items():
                if name.endswith("Texture") and isinstance(ref, dict):
                    require("textures", ref.get("index"), f"Material {i} {name}")
    for i,image in enumerate(doc.get("images", [])):
        if "bufferView" in image:
            require("bufferViews",image["bufferView"],f"Image {i}")
    if doc.get("scenes"):
        pending=list(doc["scenes"][doc.get("scene",0)].get("nodes",[]))
        seen=set()
        while pending:
            node=pending.pop()
            if node in seen:
                raise ValueError(f"Node {node} appears twice or forms a cycle. Use separate nodes for mesh instances.")
            seen.add(node)
            pending.extend(doc["nodes"][node].get("children",[]))
    for i,mesh in enumerate(doc.get("meshes",[])):
        for p in mesh["primitives"]:
            if p.get("mode",4) in (0,1,2,3):continue
            if "POSITION" not in p["attributes"]:raise ValueError(f"Mesh {i}: missing POSITION")
            for key,idx in p["attributes"].items():require("accessors",idx,f"Mesh {i} {key}")
            if "indices" in p:require("accessors",p["indices"],f"Mesh {i}")
            if "material" in p:require("materials",p["material"],f"Mesh {i}")
            count = doc["accessors"][p["attributes"]["POSITION"]].get("count")
            for key,idx in p["attributes"].items():
                if doc["accessors"][idx].get("count") != count:
                    raise ValueError(f"Mesh {i} {key} count differs from POSITION. Re-export matching vertex streams.")
            streams = dict(p["attributes"])
            if "indices" in p:
                streams["indices"] = p["indices"]
            for key,idx in streams.items():
                accessor = doc["accessors"][idx]
                if "bufferView" in accessor:
                    require("bufferViews",accessor["bufferView"],f"Mesh {i} {key}")


def validate_surfaces(doc):
    """Report unbound geometry and missing image channels before a native build."""
    for mesh_index, mesh in enumerate(doc.get("meshes", [])):
        for j, prim in enumerate(mesh["primitives"]):
            label = f"Mesh {mesh_index}, surface {j}"
            if "material" not in prim:
                raise ValueError(f"{label} needs a material. Assign one before compiling.")
            material = doc["materials"][prim["material"]]
            for group in (material, material.get("pbrMetallicRoughness", {})):
                for name, ref in group.items():
                    if not name.endswith("Texture") or not isinstance(ref, dict):
                        continue
                    texture = doc["textures"][ref["index"]]
                    if "source" not in texture:
                        raise ValueError(f"{label} {name} has no standard image. Supply a PNG or JPEG fallback.")
                    if name == "baseColorTexture":
                        from automotive import sampler_uv
                        key = f"TEXCOORD_{sampler_uv(ref)[0]}"
                        if key not in prim["attributes"]:
                            raise ValueError(f"{label} {name} needs {key}. Re-export the UV set.")


def safe_asset(root, relative):
    import stat
    relative = Path(relative)
    if relative.anchor or ".." in relative.parts or ":" in str(relative):
        raise ValueError("Unsafe external asset path")
    path = root.resolve()
    for part in relative.parts:
        path = path / part
        if getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or path.is_symlink():
            raise ValueError("Linked asset paths are unsupported")
    if not path.is_file() or not path.resolve(strict=True).is_relative_to(root.resolve()):
        raise ValueError("Expected a regular asset inside the model directory")
    return path


def local_asset(root, uri):
    """Resolve glTF URI dot segments without ever opening a discarded path."""
    from asset_paths import safe_member_segment

    if any(ord(character) < 32 for character in uri):
        raise ValueError("Invalid control character in external asset URI")
    parts = urlsplit(uri)
    if (parts.scheme or parts.netloc or "?" in uri or "#" in uri
            or not parts.path or parts.path.startswith("/")):
        raise ValueError("Expected a relative local asset URI")
    segments = []
    for encoded in parts.path.split("/"):
        segment = unquote(encoded, errors="strict")
        if "/" in segment or (segment == ".." and encoded != ".."):
            raise ValueError("Unsafe encoded path segment in external asset URI")
        if segment == ".":
            continue
        if segment == "..":
            if not segments:
                raise ValueError("Unsafe external asset path: URI leaves the model directory")
            segments.pop()
        else:
            if not safe_member_segment(segment):
                raise ValueError("Unsafe external asset URI")
            segments.append(segment)
    if not segments:
        raise ValueError("External asset URI must name a file")
    return safe_asset(root, Path(*segments))


def _read_source(path):
    if path.suffix.lower() != ".gltf":
        return read_glb(path)
    doc = json.loads(read_limited(path, MAX_GEOMETRY_BYTES, "glTF"))
    if doc.get("asset", {}).get("version") != "2.0":
        raise ValueError("expected glTF 2.0")
    buffer, = doc["buffers"]
    target = local_asset(path.parent, buffer["uri"])
    data = read_limited(target, MAX_GEOMETRY_BYTES, "External geometry buffer")
    if len(data) != buffer["byteLength"]:
        raise ValueError("external buffer length mismatch")
    return doc, memoryview(data)


def entry(records, index):
    if type(index) is not int or not 0 <= index < len(records):
        raise ValueError("invalid glTF index")
    return records[index]


def rows(doc, data, index, shape, types, *, normalized=False):
    a = entry(doc["accessors"], index)
    if a["type"] != shape or a["componentType"] not in types or bool(a.get("normalized")) != normalized or "sparse" in a:
        raise ValueError("unsupported accessor encoding")
    view = entry(doc["bufferViews"], a["bufferView"])
    fmt = {5121:"B", 5123:"H", 5125:"I", 5126:"f"}[a["componentType"]]
    components = {"SCALAR":1,"VEC2":2,"VEC3":3,"VEC4":4,"MAT4":16}[shape]
    element = struct.Struct("<" + fmt * components)
    count, start = a["count"], view.get("byteOffset", 0)
    offset, size = a.get("byteOffset", 0), view["byteLength"]
    stride = view.get("byteStride", element.size)
    if type(count) is int and count > 10_000_000:
        raise ValueError("Accessor exceeds 10 million rows. Split the mesh before import.")
    if (any(type(n) is not int for n in (count,start,offset,size,stride))
            or view["buffer"] != 0 or count < 1 or start < 0 or offset < 0 or stride < element.size
            or stride % struct.calcsize(fmt) or (start + offset) % struct.calcsize(fmt)
            or offset + (count-1)*stride + element.size > size or start+size > len(data)):
        raise ValueError("accessor exceeds buffer view or is misaligned")
    if stride == element.size:
        begin = start + offset
        return list(element.iter_unpack(memoryview(data)[begin:begin + count*stride]))
    return [element.unpack_from(data, start + offset + i*stride) for i in range(count)]


def vertex_colours(doc, data, index, count):
    """glTF COLOR_0 is linear. Private GTA attributes contain masks/light ids."""
    a = entry(doc["accessors"], index)
    kind, shape = a["componentType"], a["type"]
    if shape not in ("VEC3","VEC4") or a["count"] != count:
        raise ValueError("Invalid vertex colour shape or count")
    source = rows(doc,data,index,shape,(5121,5123,5126),normalized=kind!=5126)
    scale = 255/{5121:255,5123:65535,5126:1}[kind]
    result = []
    for value in source:
        if not all(0 <= x*scale <= 255 for x in value):
            raise ValueError("Invalid vertex colour value")
        result.append(bytes(round(x*scale) for x in value) + (b"\xff" if shape=="VEC3" else b""))
    return result


def primitive_streams(doc, data, prim):
    if prim.get("mode", 4) != 4 or prim.get("targets") or prim.get("extensions"):
        raise ValueError("expected an uncompressed triangle-list primitive without morph targets")
    attrs = prim["attributes"]
    def floats(key, shape):
        return rows(doc, data, attrs[key], shape, (5126,))
    positions = floats("POSITION","VEC3")
    converted = [(x,-z,y) for x,y,z in positions]
    normals = floats("NORMAL", "VEC3") if "NORMAL" in attrs else None
    tangents = floats("TANGENT", "VEC4") if "TANGENT" in attrs else None
    uv_sets = {k: floats(k, "VEC2") for k in attrs if k.startswith("TEXCOORD_")}
    indices = ([v for v, in rows(doc,data,prim["indices"],"SCALAR",(5121,5123,5125))]
               if "indices" in prim else list(range(len(positions))))
    if len(indices)%3 or not indices or max(indices)>=len(positions):
        raise ValueError("Invalid triangle indices. Re-export indexed triangles.")
    if normals is None:
        from surface_frame import normals as generate_normals
        normals=generate_normals(positions,indices)
    return converted, normals, tangents, uv_sets, indices


def encode_part(positions, normals, tangents, uv_sets, indices, material):
    import math
    from vertex_attributes import encode_uv
    quant, packed = encode_positions(positions)
    if tangents is None:
        # Without a normal texture the tangent frame has no visual effect.
        tangents = []
        for x,y,z in normals:
            tx,ty,tz = (-y,x,0.) if abs(z)<0.9 else (0.,-z,y)
            length = math.hypot(tx,ty,tz)
            tangents.append((tx/length,ty/length,tz/length,1.))
    primary = uv_sets.get("TEXCOORD_0", [(0.,0.)]*len(positions))
    shading = encode_shading_streams(normals,tangents,primary,[0]*len(positions),uv_format=0x42)
    vertex = bytearray(0x80)
    struct.pack_into("<I",vertex,0x5c,512)
    vertex[0x60:0x80] = quant
    streams = [(0,0x42,packed), (2,0x21,shading[2]),
                               (11,0x27,shading[11]), (3,0x42,shading[3])]
    for key, uv in uv_sets.items():
        channel = int(key.split("_")[1])
        if channel > 3:
            raise ValueError("unverified native UV channel")
        if channel:
            streams.append(((3,4,14,15)[channel],0x42,encode_uv(uv,0x42)))
    for slot, fmt, section in streams:
        offset = len(vertex)
        if offset >= (1 << 25) or offset % 2:
            raise ValueError("vertex stream offset exceeds native header encoding")
        struct.pack_into("<I",vertex,4*slot,((offset//2)<<8)|fmt)
        vertex.extend(section)
    index_data = encode_meshlets(positions, indices)
    return bytes(vertex),index_data,dict(vertexCount=len(positions),indexCount=len(indices),
                                         indexEncoding="meshlets",material=material)


def compile_primitive(doc,data,prim):
    pos, normals, tangents, uv, indices = primitive_streams(doc,data,prim)
    return encode_part(pos,normals,tangents,uv,indices,prim.get("material"))


def partition_primitive(doc,data,prim):
    pos, normals, tangents, uv, indices = primitive_streams(doc,data,prim)
    if len(indices)%3:
        raise ValueError("incomplete triangle list")
    # Three unique remap entries per triangle is the worst case for the u16 field.
    for start in range(0,len(indices),65535):
        batch = indices[start:start+65535]
        used = list(dict.fromkeys(batch))
        if min(used)<0 or max(used)>=len(pos):
            raise ValueError("index outside source vertex buffer")
        remap = {src:local for local,src in enumerate(used)}
        select = lambda values: [values[i] for i in used]
        yield encode_part(select(pos),select(normals),select(tangents) if tangents else None,
                          {key:select(values) for key,values in uv.items()},
                          [remap[i] for i in batch],prim.get("material"))


def compile_geometry(source, destination, *, rigid_skeleton=False):
    doc,data = read_geometry_source(source)
    if destination.exists():
        raise FileExistsError(destination)
    with TemporaryDirectory(dir=destination.parent) as temp:
        stage = Path(temp)/"geometry"
        stage.mkdir()
        result = []
        system, graphics = Section(0x50000000), Section(0x60000000)
        for mesh, definition in enumerate(doc["meshes"]):
            group = []
            for primitive, prim in enumerate(definition["primitives"]):
                for part,(vertex,indices,record) in enumerate(partition_primitive(doc,data,prim)):
                    vertex_at = place_buffer(system,graphics,vertex,9)
                    index_at = place_buffer(system,graphics,indices,8)
                    record.update(mesh=mesh,primitive=primitive,part=part,vertexDescriptor=vertex_at,indexDescriptor=index_at)
                    group.append(record)
            model = place_model(system, group)
            for record in group:
                record["modelRecord"] = model
            result.extend(group)
        if not result:
            raise ValueError("no geometry")
        if rigid_skeleton:
            from vehicle_skeleton import place_skeleton
            skin, = doc["skins"]
            matrices = rows(doc,data,skin["inverseBindMatrices"],"MAT4",(5126,))
            header = place_skeleton(system,doc["nodes"],skin,matrices)
            for record in result:
                record["skeletonHeader"] = header
        for record in result:
            for field,value in record.items():
                if isinstance(value,Address):
                    record[field]=value.offset(1)
        graphics=graphics.finish()
        system=system.finish()
        (stage/"descriptors.bin").write_bytes(system)
        (stage/"graphics.bin").write_bytes(graphics)
        (stage/"geometry.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
        (stage/"scene.json").write_text(json.dumps({key:doc[key] for key in
            ("asset","scene","scenes","nodes","materials","extensionsUsed") if key in doc},indent=2),encoding="utf-8")
        stage.rename(destination)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--rigid-skeleton",action="store_true")
    args = parser.parse_args()
    compile_geometry(args.source,args.destination,rigid_skeleton=args.rigid_skeleton)
