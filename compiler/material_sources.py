"""Preserve original material inputs in the package for independent resource authoring."""
import base64
import hashlib
from glb_geometry import entry, local_asset, read_geometry_source, read_limited


# An 8K RGBA texture can approach 256 MiB before compression. Allow container
# overhead while keeping the decoded pixel budget and a bounded encoded read.
MAX_TEXTURE_BYTES = 272 << 20
MAX_TEXTURE_PIXELS = 8192 * 8192


def store_materials(source, output, *, geometry=None):
    doc,data=read_geometry_source(source) if geometry is None else geometry
    if not doc.get("materials"):return {}
    images=[]
    for image in doc.get("images",[]):
        payload,ext=image_bytes(source,doc,data,image)
        digest=hashlib.sha256(payload).hexdigest()
        dest=output/"images"/(digest+"."+ext);dest.parent.mkdir(exist_ok=True)
        dest.write_bytes(payload)
        images.append({"path":dest.relative_to(output).as_posix(),"sha256":digest})
    from copy import deepcopy
    return {"materials":deepcopy(doc["materials"]),"textures":doc.get("textures",[]),
            "samplers":doc.get("samplers",[]),"images":images,
            "primitives":[{"mesh":i,"materialIndices":[p.get("material") for p in mesh["primitives"]]}
                          for i,mesh in enumerate(doc["meshes"])]}


def image_bytes(source,doc,data,image):
    from source_livery import PrintImage, render
    if isinstance(image, PrintImage):
        from io import BytesIO
        result = BytesIO()
        render(source,doc,data,image).save(result, format="PNG", compress_level=2)
        return result.getvalue(), "png"
    if "bufferView" in image:
        view=entry(doc["bufferViews"],image["bufferView"])
        start, size = view.get("byteOffset", 0), view["byteLength"]
        if (type(start) is not int or type(size) is not int or view["buffer"] != 0
                or start < 0 or size <= 0 or start + size > len(data)):
            raise ValueError("invalid image extent")
        if size > MAX_TEXTURE_BYTES:
            raise ValueError("Encoded texture exceeds 272 MiB")
        payload = bytes(data[start:start + size])
    elif image["uri"].startswith("data:"):
        header,encoded=image["uri"].split(",",1)
        if not header.endswith(";base64"):raise ValueError("unsupported inline image")
        if len(encoded) > ((MAX_TEXTURE_BYTES + 2) // 3) * 4:
            raise ValueError("Encoded texture exceeds 272 MiB")
        payload = base64.b64decode(encoded, validate=True)
    else:
        path = local_asset(source.parent, image["uri"])
        payload = read_limited(path, MAX_TEXTURE_BYTES, "Encoded texture")
    if len(payload) > MAX_TEXTURE_BYTES:
        raise ValueError("Encoded texture exceeds 272 MiB")
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):ext="png"
    elif payload.startswith(b"\xff\xd8\xff"):ext="jpg"
    elif payload.startswith(b"\xabKTX 20\xbb\r\n\x1a\n"):ext="ktx2"
    else:raise ValueError("unsupported image encoding")
    if ext=="ktx2":
        import struct
        if len(payload) < 80:
            raise ValueError("Invalid KTX2 header")
        width,height=struct.unpack_from("<II",payload,20)
    else:
        from io import BytesIO
        from PIL import Image
        with Image.open(BytesIO(payload)) as surface:
            width,height=surface.size
    if not (0<width<=16384 and 0<height<=16384 and width*height<=MAX_TEXTURE_PIXELS):
        raise ValueError("Texture exceeds the supported pixel budget")
    return payload,ext
