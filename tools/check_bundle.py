"""Verify the source archive and the pinned starter and image encoder without executing any entry."""
from pathlib import Path, PurePosixPath
import stat
import hashlib
import sys

if __package__:
    from . import encoder_release as encoder
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import encoder_release as encoder
import zipfile

BANNED = set((".exe .dll .asi .zip .rar .whl .nupkg .msi .pdb .lib .pyc .pfx .pem .rpf .zft .zmt .pso "
              ".yft .ytd .ybn .vadd .so .7z .tar .gz .log .vhd .vhdx .obj .bin .cache .dxil .class "
              ".pyd .cab .msix .dylib .key .deb .appx .gltf .meta .bak").split())
# Reviewed with the pinned encoder. A placeholder file must not satisfy this gate.
ENCODER_NOTICES = {
    "compiler/prebuilt/RUST-LIBRARY.txt": "1232786a7fe0072ed4b970520ff4269c9e686c406311af8350b555ea4e8c040e",
    "compiler/prebuilt/NOTICES.md": "cd908042f1288863453f4efb4249f187297b5fbe986a1cea7dfe3b55d984e53f",
    "compiler/prebuilt/LICENSES.txt": "5f41d5f2d9d1f30b88b08552104abd6c3083c8aaa0fc41df5784de9219afb9b6",
}
STARTER = "VehicleForge.exe"
STARTER_SHA256 = "e27e25845309c1674931a5889692db3ab847cb427c46624728d47bf4c24a210c"
STARTER_INPUTS = {
    "tools/studio_entry.c": "a7e43b89c994cb65c6e6b837c278f7e3fa3cc09da651c1a38a79279745199e9c",
    "tools/studio_entry.rc": "4befe22030b11b2c60b0c153cc033c118e4f6dd2f2fcd3669f1729525a5ef77e",
    "tools/Build-Starter.ps1": "1ce75e5be5dbe660b6f6f9903267becfc2226752f4e321ded619421ca6f57102",
    "assets/branding/app.ico": "a572ba39c9b9999e788d95c6b6883cda08e4ab42fea590c40a1e1f533b6527f3",
}
REQUIRED = {STARTER, *STARTER_INPUTS, encoder.PACKAGE,"tools/encoder_release.py","tools/build_texture_encoder.py",
            *ENCODER_NOTICES,
            "compiler/texture_dictionary/src/bin/vehicle-texture-encoder.rs","studio/gta5_reader.py","studio/gta5_records.py","studio/reader_setup.py",
            "Start Vehicle Forge.cmd","tools/bootstrap.py","tools/setup_sources.py","studio/main.py",
            "LICENSE","THIRD_PARTY_NOTICES.md","tools/check_studio_env.py","studio/launch_site.py",
            "studio/system_page.py","compiler/texture_dictionary/Cargo.toml",
            *(f"studio/windows-runtime-py3{minor}.lock" for minor in range(12,16)),
            "vehicle_runtime/player.py","vehicle_runtime/managed_player.py","vehicle_runtime/launch_preferences.py",
            "vehicle_runtime/source_player.py","vehicle_runtime/player_component.py",
            "engine_sound/__init__.py","engine_sound/__main__.py","engine_sound/native/enginesynth.cpp",
            "engine_sound/native/telemetry.cpp","engine_sound/player.py","engine_sound/design.py","docs/ENGINE_SOUND.md",
            "vehicle_runtime/core.py","vehicle_runtime/platform_support.py","vehicle_runtime/stock_player.py","vehicle_runtime/stock_vfs.py",
            "vehicle_runtime/stock-runtime.json",
            "vehicle_runtime/layered_startup.py","docs/DISTRIBUTION.md","docs/ENCODER-NOTICES.txt",
            "tools/build_player_component.py","tools/runner_adapter.py","tools/runner_architecture.py",
            *(f"tools/runner-patches/{name}.patch" for name in ("lmb","vodka-090","vodka-072","startup-archive-overlay")),
            "vehicle_runtime/runner_storage.py","vehicle_runtime/compatibility.py","compiler/workspace_paths.py",
            "compiler/texture_dictionary/Cargo.lock","tools/gta5/Read.csproj",
            "tools/gta5/packages.lock.json","examples/kiri86/kiri86.vehicle","examples/kiri86/kiri86.glb"}


def check_source(path, header=None):
    if header is None:
        with path.open("rb") as f:
            header=f.read(96)
    if (path.suffix.lower() in BANNED or path.name.casefold() in
            {"1.0.2.1.json","natives.1.0.2.1.json","multi-host.json","runner.json","active-runner.json",
             "workspace-v1.json","addons.tsv","launcher-config.json","lmb.toml",".vodka-install.lock",".gitmodules"} or
            header.startswith((b"MZ",b"PK\x03\x04",b"\x7fELF",b"version https://git-lfs.github.com/spec/"))):
        raise ValueError(f"Unexpected binary, local input or LFS pointer in {path}")


def verify(archive):
    seen=set()
    notices_left=set(ENCODER_NOTICES)
    inputs_left=set(STARTER_INPUTS)
    sources={}
    with zipfile.ZipFile(archive) as z:
        for i in z.infolist():
            p=PurePosixPath(i.filename)
            if (not p.parts or p.parts[0]!="vehicle-forge-main" or ".." in p.parts
                    or "\\" in i.filename or ":" in i.filename or stat.S_ISLNK(i.external_attr >> 16)
                    or i.external_attr & 0x400 or i.flag_bits & 1 or i.orig_filename != i.filename
                    or any(s.casefold() in {".git", ".venv", "node_modules", "__pycache__", "gamedata",
                                             "target", "localrunnerapprovals", "offline", "runnersessions", "gameenvironments", "dist", "build"} for s in p.parts)
                    or any(s.endswith((" ", ".")) for s in p.parts)):
                raise ValueError("Invalid source archive path")
            if i.is_dir():
                continue
            key="/".join(p.parts[1:]).casefold()
            if key.endswith((".glb", ".vehicle")) and not any(
                    key == base + ext for base in ("examples/kiri86/kiri86", "examples/kestrel/kestrel",
                                                    "tests/fixtures/panel_vehicle/panel_vehicle")
                    for ext in (".glb", ".vehicle")):
                raise ValueError(f"Unreviewed vehicle input {p}")
            if key in seen:
                raise ValueError(f"Duplicate path {p}")
            seen.add(key)
            relative = "/".join(p.parts[1:])
            if relative in ENCODER_NOTICES:
                notices_left.remove(relative)
                limit = 2 * 1024**2 if relative == "compiler/prebuilt/RUST-LIBRARY.txt" else 1024**2
                if (i.file_size > limit or hashlib.sha256(z.read(i).replace(b"\r\n", b"\n")).hexdigest()
                        != ENCODER_NOTICES[relative]):
                    raise ValueError(f"Unreviewed encoder notice {relative}")
            if relative in STARTER_INPUTS:
                inputs_left.remove(relative)
                if i.file_size > 1024**2 or hashlib.sha256(z.read(i)).hexdigest() != STARTER_INPUTS[relative]:
                    raise ValueError(f"Unverified starter input {relative}")
            if relative == STARTER:
                if (i.filename != "vehicle-forge-main/" + STARTER or i.file_size != 27136 or
                        hashlib.sha256(z.read(i)).hexdigest() != STARTER_SHA256):
                    raise ValueError("Unverified or misplaced Windows starter")
                continue
            if relative == encoder.PACKAGE:
                if (i.filename != "vehicle-forge-main/" + encoder.PACKAGE or
                        i.file_size != encoder.SIZE or
                        hashlib.sha256(z.read(i)).hexdigest() != encoder.SHA256):
                    raise ValueError("Unverified or misplaced vehicle encoder")
                continue
            with z.open(i) as f:
                check_source(p, f.read(96))
            prefix = "compiler/texture_dictionary/"
            if relative.startswith(prefix):
                item = relative[len(prefix):]
                if item in ("Cargo.toml", "Cargo.lock") or item.startswith("src/"):
                    if i.file_size > 4 * 1024**2:
                        raise ValueError("Unexpected encoder input size")
                    sources[item] = hashlib.sha256(z.read(i)).hexdigest()
        if encoder.source_id(sources) != encoder.SOURCE_ID:
            raise ValueError("Vehicle encoder does not match the archived Rust sources")
        if inputs_left or notices_left or not {n.casefold() for n in REQUIRED} <= seen or z.testzip():
            raise ValueError("Incomplete source archive")
    return len(seen)


if __name__=="__main__":
    print(verify(sys.argv[1]), "source files")
