# Linux development

Use Studio on Linux to edit projects, manage libraries, prepare resources and compile
packages offline. The bundled Kiri '86 project works without game files. Compiling
vehicles requires the appropriate [local resources](RESOURCES.md).

## Run from source

Use Python 3.12-3.15 with venv. The commands below target Ubuntu 24.04 with Python 3.12.
The desktop needs Qt's X11 libraries and OpenGL. The list also includes Mesa, Xvfb
and xauth for headless verification.

```sh
sudo apt-get update
sudo apt-get install -y python3-venv git build-essential xdg-utils fonts-dejavu-core \
  libegl1 libgl1 libgl1-mesa-dri libegl-mesa0 libglx-mesa0 libxkbcommon-x11-0 libdbus-1-3 \
  libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 \
  libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 xvfb xauth
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r studio/requirements-linux.txt
python studio/main.py
```

## Build and check the encoder

Install Rust with Cargo (Rust 1.95 or newer). In the same virtual environment, run

```sh
python tools/build_preflight.py encoder
cargo build --locked --release --manifest-path compiler/texture_dictionary/Cargo.toml \
  --bin vehicle-texture-dictionary
install -m 755 "${CARGO_TARGET_DIR:-compiler/texture_dictionary/target}/release/vehicle-texture-dictionary" tools/
python -I -B tests/encoder_smoke.py
```

The last command converts a small generated PNG through the vehicle importer.
Linux uses `tools/vehicle-texture-dictionary`. Windows uses `tools/vehicle-texture-dictionary.exe`.

## Verify on a headless machine

```sh
export QT_OPENGL=software LIBGL_ALWAYS_SOFTWARE=1
xvfb-run -a python studio/main.py --verify-offline
xvfb-run -a python tools/regression.py
```

The startup check opens and validates the example, visits the lighting editor and
reads back the OpenGL framebuffer. Tests that depend on the Windows kernel, Windows
programs or optional game resources report skips where those dependencies are absent.

## Storage and platform limits

By default Studio uses `$XDG_DATA_HOME/VehicleForge` and `$XDG_CONFIG_HOME/VehicleForge`.
Unset or relative XDG roots fall back to `~/.local/share` and `~/.config`.
Explicit `LOCALAPPDATA` and `APPDATA` overrides take precedence for isolated runs.

Use **Compile** to build a package offline. Native VISE runner builds, pairing,
installing or removing packages in a runner profile, staging startup resources,
compact game environments and launching or testing the game require Windows.
Use the Python entry point above on Linux. The PowerShell launcher targets Windows.
