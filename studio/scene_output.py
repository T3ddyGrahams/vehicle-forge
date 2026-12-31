"""Single embedded-buffer writer for importers feeding Studio's GLB reader."""
import json
import struct

import numpy as np

from glb_geometry import MAX_GEOMETRY_BYTES


class SceneOutput:
    def __init__(self):
        self.doc = dict(asset={"version":"2.0","generator":"Vehicle Forge"}, scene=0,
                        scenes=[{"nodes":[]}], nodes=[], meshes=[], accessors=[], bufferViews=[],
                        materials=[], images=[], textures=[])
        self.blob = bytearray()

    def view(self, data):
        blob = self.blob
        padding = -len(blob) % 4
        if 28 + len(blob) + padding + len(data) > MAX_GEOMETRY_BYTES:
            raise ValueError("Combined geometry and textures exceed the supported GLB size of 1 GiB.")
        blob.extend(bytes(padding))
        views = self.doc["bufferViews"]
        views.append(dict(buffer=0, byteOffset=len(blob), byteLength=len(data)))
        blob.extend(data)
        return len(views)-1

    def accessor(self, data, kind, indices=False):
        data = np.asarray(data, dtype="<u4" if indices else "<f4")
        entry = dict(bufferView=self.view(data.tobytes()), type=kind,
                     count=data.size if indices else len(data), componentType=5125 if indices else 5126)
        if kind == "VEC3":
            entry.update(min=data.min(0).tolist(), max=data.max(0).tolist())
        self.doc["accessors"].append(entry)
        return len(self.doc["accessors"])-1

    def write(self, destination):
        doc, blob = self.doc, self.blob
        blob.extend(bytes(-len(blob)%4))
        doc["buffers"]=[dict(byteLength=len(blob))]
        header=json.dumps(doc,separators=(",",":"),allow_nan=False).encode()
        header+=b" "*(-len(header)%4)
        if 28 + len(header) + len(blob) > MAX_GEOMETRY_BYTES:
            raise ValueError("The complete scene exceeds the supported GLB size of 1 GiB.")
        with destination.open("xb") as stream:
            stream.write(struct.pack("<4sIII4s",b"glTF",2,28+len(header)+len(blob),len(header),b"JSON"))
            stream.write(header)
            stream.write(struct.pack("<I4s",len(blob),b"BIN\0"))
            stream.write(blob)
