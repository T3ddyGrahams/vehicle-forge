"""Exercise a freshly built host encoder through the vehicle importer's material path."""
from pathlib import Path
import struct
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / part) for part in (".", "compiler", "research")]
from import_reference_vehicle import material_compiler
from native_materials import solid_png
from reference_fragment import PHYSICAL, ReferenceFragment
from vehicle_runtime.helper_status import capabilities


def main():
    # No donor assets or existing conversion cache. The Rust helper checks
    # the packed dictionary and round-trips the compressed mip chain.
    with tempfile.TemporaryDirectory() as temp:
        fragment = ReferenceFragment.__new__(ReferenceFragment)
        fragment.v, fragment.p = bytearray(), bytearray()
        compiler = material_compiler(fragment, {"shaders": []}, Path(temp), ROOT / "tools")
        if capabilities(compiler.tool) is None:
            raise RuntimeError("Build the native texture encoder and copy it to tools/ first")
        obj = compiler.texture(solid_png([80, 160, 40, 255]), linear=False)
        if not fragment.p or struct.unpack_from("<Q", fragment.v, obj + 24)[0] != PHYSICAL:
            raise RuntimeError("No valid texture payload was attached")
        if fragment.ptr(obj + 40) != obj + 80:
            raise RuntimeError("Invalid texture link")
        print(f"{compiler.tool.name} converted a synthetic 4x4 PNG and attached the texture")


if __name__ == "__main__":
    main()
