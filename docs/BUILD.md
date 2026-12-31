# Windows build guide

Use the [Windows alpha](../README.md) to run Studio without a compiler. The instructions below cover source development. For release builds, see [Studio updates](STUDIO_UPDATES.md) and [distribution](DISTRIBUTION.md).

For the separate source ZIP and original runner preflight, see [runner contracts](RUNNER_CONTRACT.md). Building a private runner establishes no public installation path.

**Developer Preview · source ZIP.** For normal use start with the [illustrated guide](QUICK_START.md). The [source distribution policy](DISTRIBUTION.md) permits two pinned project binaries, the [Windows starter](WINDOWS_ENTRY.md) and [x64 image encoder](../compiler/prebuilt/NOTICES.md). Changing either build requires fresh review and approval. The source archive excludes compiled editors, external readers, runner executables, SDKs and diagnostic plugins.

## Feature requirements

| Operation | Required and when | Code path |
|---|---|---|
| Start, edit, preview, GLB/glTF, reopen projects | Standard Windows x64 CPython 3.12–3.15 with the matching eight locked packages. Built-in Windows PowerShell for private Python acquisition. Import and version probes validate usage. | `Start Vehicle Forge.cmd`, `tools/bootstrap.py`, `tools/check_studio_env.py` |
| Prepare the verified original player | Existing complete Windows x64 installation, original game files and a local game volume with hardlinks. No Git, SDK or custom runner. | [Original installation](ORIGINAL_RUNNERS.md), vehicle_runtime/stock_player.py |
| Prepare an isolated runner from original source (developer opt-in only) | Rust 1.100.0 Windows MSVC, locked crates, MSVC x64 and Windows SDK. Requires the reviewed original sources, VISE headers and Direct3D runtime. [Build and trust contract](RUNNER_CONTRACT.md). | vehicle_runtime/source_player.py, tools/runner_adapter.py |
| Install original VISE | Verified original or eligible adapted profile, complete runtime and explicit pairing. No compiler for this step. | vehicle_runtime/player.py, local_pairing.py |
| Reuse prepared resources or play installed packages | Matching profile, startup method and package checks. No new Rust, C++ or diagnostic build. | `studio/runner_setup.py`, `vehicle_runtime/launcher_link.py` |
| Link a legacy adapted launcher | On first link or helper change, Windows .NET Framework's `csc.exe` compiles the small C# Play helper locally. No .NET 8 SDK or native compiler for this step. Keep the corresponding Python environment available. | `vehicle_runtime/launcher_link.py`, [Play](PERSISTENT_PLAY.md) |
| Save Play shortcut for an original runner | Prepared profile, current editor runtime, Windows PowerShell and Windows Shell. No compiler. | [Play](PERSISTENT_PLAY.md) |
| Compile new vehicles | Included x64 image encoder, compatible runner resources and clear files or an authorized XML export. Optional developer builds require Rust, Cargo, MSVC linker and Windows SDK. | `tools/setup_sources.py`, `studio/project.py` |
| New GTA V conversion | Included Python reader for supported OPEN Legacy and Enhanced resources. Windows tar for compatible RAR archives, or select an extracted folder. | [Reader scope](GTA-V.md), `studio/gta5_reader.py`, `studio/gta5_records.py` |
| Optional developer probe | C++20 with Windows SDK, CMake 3.20+, CTest for checks, matching authorized VISE headers for the plugin. | `CMakeLists.txt` |

## Compiler setup

Normal startup installs the [reviewed image encoder](../compiler/prebuilt/NOTICES.md) from the ZIP after verifying its size, hash and matching Rust inputs. No separate application download is needed. The source preview includes no protected-resource reader. Use a [verified export](RESOURCES.md#protected-startup-file) when needed. Use **Set up vehicle compiler** for a local developer build. A cache hit verifies the source key, executable hash and required capabilities first. Cached outputs live under `Compiler/<key>` in the selected workspace. The default workspace is `%LOCALAPPDATA%\VehicleForge`. The key covers the encoder manifest, Cargo.lock, source files, x64 target, binary, build mode, feature selection and recipe version. A different extraction directory is immaterial. Damaged output, capability mismatch or changed inputs prevent reuse. Studio can restore a damaged copy from the verified ZIP contents.

The old development setup combined Rust, MSVC, SDK, CMake, Git and native host work. In the source preview the local Rust build still links against Microsoft system libraries. The current lock has no separate C++ build dependency for the encoder. Cargo resolves its pinned OpenRage dependency with built-in Git support. Git CLI, CMake, CTest and the Visual Studio IDE are unnecessary for this path. The probe compiles and links a small Rust program for `x86_64-pc-windows-msvc`. The Visual C++ Redistributable supplies runtime libraries only.

The optional developer setup tries installed tools and the local cache first. It offers the pinned rustup bootstrap for minimal Rust 1.95.0 and requests Microsoft Build Tools 2022 x86/x64 tools and Windows 11 SDK 22621 only if needed. [Microsoft component catalog](https://learn.microsoft.com/en-us/visualstudio/install/workload-component-id-vs-build-tools?view=vs-2022). Check the displayed cost and prompts. Only the verified Microsoft installer can request elevation. It may require a later restart. No automatic reboot. Exact installer URLs and SHA-256 values are in `tools/setup_sources.py`. The earlier full configuration took roughly 7 GB. A smaller clean-machine total has yet to be measured.

## Developer commands

Run these separately from the source root in a prepared environment. The PowerShell entry point is for developers with an installed Python and supports `-Python` and `-WheelDirectory`. Use the root command file for normal startup.

```powershell
.\tools\Start-Studio.ps1 -VerifyOffline
python tools/build_preflight.py encoder
.\tools\Build.ps1
.\tools\Start-Studio.ps1 -BuildEncoder -VerifyOffline
python tools/regression.py
```

`Build.ps1 -Offline` requires a cached encoder or all build inputs locally. Both encoder commands use the same local build and reuse path. Cargo uses `--locked --release` with the manifest in `compiler/texture_dictionary`. Release here means optimized local code. Missing pinned crates or the Git revision require connectivity on a first build. Keep all generated files except the approved, pinned encoder out of the source archive.

## Optional developer diagnostics

The optional [engine sound](ENGINE_SOUND.md) simulation uses `-DENGINE_SOUND=ON` in a separate build directory. Keep this option off for ordinary builds. Offline synthesis requires no VISE headers. An additional telemetry module is outside the approved six-file player configuration.

Only use a dedicated and explicitly approved developer pairing. The player setup never acquires the SDK, builds or installs `vehicle_runtime.asi`. A developer with a separately authorized matching include directory containing `vise_game.hpp` can use the following commands after setting `VISE_INCLUDE_DIR` in their own shell.

```powershell
cmake -S . -B build/runtime -A x64 -DVISE_INCLUDE_DIR="$env:VISE_INCLUDE_DIR"
cmake --build build/runtime --config Release
ctest --test-dir build/runtime -C Release --output-on-failure --no-tests=error
```

Without headers only the standalone probe and its available tests are built. Building a plugin grants no approval to activate it. Keep the existing, separately approved developer set isolated. The optional module records model checks, registration JSON and registry snapshots. These are unavailable in normal player mode. See [pairing rules](RUNNER_PROFILES.md).

## Windows ZIP for local acceptance

Check the source tree only. From an intended clean revision use `git archive --format=zip --prefix=vehicle-forge-main/ --output=../vehicle-forge-main.zip HEAD` then `python tools/check_bundle.py ../vehicle-forge-main.zip`. This command excludes uncommitted changes. A working-tree review must separately inventory those changes. No upload or deployment is part of this procedure.
