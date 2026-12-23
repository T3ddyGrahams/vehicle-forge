# Vehicle Forge

![Vehicle Forge](assets/branding/banner.svg)

**Developer Preview · Windows x64 · Source only**

Create independent GTA VI vehicle add-ons from your own 3D models. Vehicle Forge Studio lets you inspect, configure, compile and install vehicles without replacing the original game vehicles. [Vise Forge](https://github.com/zexrox/vise-forge) is the companion in-game menu used to find and spawn them.

![Vehicle Forge development progress](https://raw.githubusercontent.com/zexrox/vehicle-forge/refs/heads/progress-assets/dashboard.svg)

[Detailed progress report, evidence, and latest validated source revision](https://github.com/zexrox/vehicle-forge/blob/progress-assets/report.md) · [Calculation method](docs/PROGRESS.md) · [Initial reviewed snapshot](docs/progress/report.md)


[Quick Start](docs/QUICK_START.md) · [Build guide](docs/BUILD.md) · [Compatibility](docs/RUNNER_PROFILES.md) · [Issues](https://github.com/zexrox/vehicle-forge/issues)

![Kiri ’86 in Vehicle Forge Studio](docs/screens/editor.png)

## What you can do

- Import, edit and preview vehicles with textures in an interactive 3D workspace.
- Configure wheels, seats, handling, materials, components and light emitters, including manual adjustments.
- Edit native seat and steering targets (including steering orientation), inspect recorded driver and passenger poses with fingers and native proportions, and preview locally prepared fixed-grip steering animations. Independently modeled steering wheels can use the native rotating joint across all three LODs. Native seat yaw, full runtime blending and exact hand IK remain unresolved. See the [occupant positioning research](research/OCCUPANT_POSITIONING.md) for experimental setup and limits.
- Generate three native LODs and install independent add-ons with unique vehicle identities.
- Set up a compatible runner, prepare required local game resources and launch the game from Studio.
- Manage projects, installed packages and build data in a workspace on a drive of your choice.

## Supported imports

| Format | Status |
| --- | --- |
| GLB / glTF | Supported reference workflow |
| GTA V Legacy and Enhanced mods | Experimental conversion of readable YFT/YTD, ZIP, supported RAR, extracted folders and OPEN DLC RPF packages using an optional local reader |

See the [GTA V import guide](docs/GTA-V.md) for CodeWalker setup, shared textures and conversion limits. Phoenix is the default donor (the native vehicle template); [Deviant](docs/DEVIANT.md) is experimental and requires a compatible two-door fit.

## Quick Start

### For vehicle creators

1. Download the [source ZIP](https://github.com/zexrox/vehicle-forge/archive/refs/heads/main.zip) or clone this repository. Extract it into a dedicated folder.
2. Install [standard 64-bit Python 3.12–3.15](https://www.python.org/downloads/windows/) and, if needed, the [Microsoft VC++ x64 Redistributable](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist).
3. Open PowerShell in the extracted folder and run:

   ```powershell
   ./tools/Start-Studio.ps1
   ```

   The launcher prepares the Python environment. You can explore the included Kiri ’86 project without game files or native build tools.
4. In Studio, choose a workspace and use the **Runner Setup Wizard** to select your runner folder and authorized game files. Click **Prepare**, follow any missing-tool instructions, approve the exact local component pairing, then click **Finish**.
5. Import a vehicle, review its materials, geometry and configuration, and save it. Choose **Compile + Install** and review the package checks.
6. Click **Launch Game**. In the loaded game, open Vise Forge with F4 (or Insert for the configured overlay), choose **Vehicle Menu → Vehicle Spawner**, then select your vehicle and **Spawn and enter**.

The [illustrated Quick Start](docs/QUICK_START.md) covers each screen, workspace migration, updates and troubleshooting. Native builds require Git, Rust, C++ Build Tools, CMake and the Windows SDK; Studio identifies missing prerequisites. The integrated SixNG reader prepares resources from authorized matching GameData for title build 1.0.2.1, with AVX2 support and a verified local XML fallback. See [resource requirements](docs/RESOURCES.md).

### Linux development

Studio supports offline editing and package compilation on Linux. See the [Linux guide](docs/LINUX.md) for Python dependencies, native encoder setup, storage locations and test commands. Runner setup, installation, staging and game launch require Windows.

### For players

You need authorized compatible game files, a locally prepared runner with the verified startup integration, and Vise Forge to load installed add-ons. This preview provides source and a reference model; ready-to-install native binaries or game resources are not distributed. Use the same Studio setup and package workflow above. See [Vise Forge setup](https://github.com/zexrox/vise-forge) for the in-game companion.

## Runner compatibility

| Runner | Validation |
| --- | --- |
| VODKA 0.7.2 | Native startup, registration, spawning and driving validated |
| VODKA 0.8.1 | Original launcher Play and compact game environment validated |
| VODKA 0.9.0 | Launcher gameplay with Vise Forge and a separate upstream VISE 0.9.7 evaluation |
| LARP More Better 0.8.1 | Graphical Play in a dedicated portable launcher profile, controller driving validated |
| VODKA 0.7.7 and 0.8.0 | Native startup and registration verified; driving untested |
| VODKA 0.7.3–0.7.6 | Experimental; Cargo checks only |
| PascalVODKA and LARP City | Experimental; PascalVODKA 0.9.10 built and paired, GTX gameplay untested |

Native gameplay requires the matching title build 1.0.2.1 and a verified local startup ABI-1 integration. The wizard prepares compatible stock runners as needed; unknown executables require verification. The compact environment reads unchanged original game files directly and redirects only the mutable startup archive (approximately 4.47 GiB) into the workspace. Separate drives and supported filesystems, including a read-only VM share, can be used without hardlinks. See [full compatibility and setup evidence](docs/RUNNER_PROFILES.md).

### Play with Studio closed

Use **Compile + Install** and confirm the launcher connection when offered. For VODKA, open the linked launcher and choose **Play**. For LARP More Better, use **LMB launcher (Forge profile)** from the installation log. Keep Studio installed. The helper verifies the runner and prepares changed packages before starting the game. A bare stock executable does not perform those steps. See [launcher setup and recovery](docs/PERSISTENT_PLAY.md).

## In Studio and in game

![Kiri ’86 at the airfield in VODKA 0.8.1](docs/screens/kiri-gameplay.png)

Kiri ’86 compiled and installed successfully, spawned through Vise Forge, and was driven in the isolated VODKA 0.8.1 test environment. All 327 original vehicle models and four add-ons remained valid after driving. The [example documentation](examples/kiri86/README.md) records the exact scope, including the unresolved isolated native crash that did not recur in the controlled follow-up.

[Workspace tour](docs/WORKSPACE.md) · [Materials and lighting](docs/LIGHTING.md) · [Native validation](docs/RELEASE.md)

## Development status

Vehicle Forge is an early developer SDK. Material Preview approximates native rendering. Full damage and deformation, breakable glass, arbitrary donor compatibility, complete movable components and entity retirement remain limited or experimental. Five independent handling values have verified compiler mappings. Low/high beam position sharing, dynamic brake emission and separate native DRL, fog and center stop emitters remain open under [lighting issue #14](https://github.com/zexrox/vehicle-forge/issues/14). GTA V shared texture dictionaries and collision stability also need further work. See the [roadmap](ROADMAP.md) and [technical documentation](docs/ARCHITECTURE.md).

## Contributions

Bug reports, compatibility results, code and documentation are welcome. Include the runner and SDK versions, reproduction steps and sanitized logs where possible.

- [Contributing and testing](CONTRIBUTING.md) · [Developer guide](docs/DEVELOPER.md)
- [Open issues](https://github.com/zexrox/vehicle-forge/issues) · [Roadmap](ROADMAP.md) · [Research tools](research/README.md)
- [Support](SUPPORT.md) · [Security](SECURITY.md) · [Community guidelines](CODE_OF_CONDUCT.md)

## License and credits

Vehicle Forge's original code is [GPL-3.0-only](LICENSE), copyright © 2026 zexrox. Vise Forge is a separate MIT-licensed project. See [third-party notices](THIRD_PARTY_NOTICES.md) and [credits](CREDITS.md), including SixNG and OpenRage.

**Kiri ’86 – Low poly model** by [Daniel Zhabotinsky](https://sketchfab.com/DanielZhabotinsky), [original model on Sketchfab](https://sketchfab.com/3d-models/kiri-86-low-poly-model-5c17c582ef9549798f694b660feea42a), licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The original GLB and embedded textures are unchanged. The Studio configuration and local native conversion are Vehicle Forge adaptations. See [asset details](examples/kiri86/README.md).

Independent community project with no affiliation with Rockstar Games, Take-Two Interactive or upstream VISE maintainers.
