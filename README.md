# Vehicle Forge Studio

<!-- alpha-link -->
[![Download Latest Alpha](https://img.shields.io/badge/Download_Latest_Alpha-Windows_x64-54dfc2?style=for-the-badge&labelColor=18232e)](https://github.com/zexrox/vehicle-forge/releases/download/v0.1.0-alpha.1/Vehicle-Forge-v0.1.0-alpha.1-Windows-x64.zip)
<!-- /alpha-link -->

[![Installation Guide](https://img.shields.io/badge/Installation_Guide-25354a?style=flat-square)](docs/GETTING_STARTED.md)
[![Supported Runners](https://img.shields.io/badge/Supported_Runners-25354a?style=flat-square)](#supported-runners)
[![Report a Bug](https://img.shields.io/badge/Report_a_Bug-25354a?style=flat-square)](https://github.com/zexrox/vehicle-forge/issues/new/choose)
[![Discord](https://img.shields.io/badge/Discord-5865f2?style=flat-square)](https://discord.gg/WzYpHjx5f)
[![Changelog](https://img.shields.io/badge/Changelog-25354a?style=flat-square)](CHANGELOG.md)

**v0.1.0-alpha.1 · First Public Alpha**

Import a vehicle, inspect its surfaces in 3D and install it as an independent add-on. You can try the included Kiri ’86 without connecting a game.

**Experimental alpha for Windows x64.** Use a separate test profile. Back up your work before testing a new runner. Game files, vehicle mods and runner installations are supplied by you.

![Studio editing the included Kiri ’86 in Photo Studio](docs/screens/paint.png)

## First launch

1. Download the **Windows x64 ZIP** above. If you browse [all releases](https://github.com/zexrox/vehicle-forge/releases), choose the Windows asset under the desired tag.
2. Use **Extract All** into a new writable local folder. Keep the files together and open **VehicleForge.exe** as a normal user.
3. Allow the starter to check dependencies. Review the [Microsoft runtime terms](docs/MICROSOFT-RUNTIME.txt) covering the encoder and Vise Forge. Choose **Work offline** to explore the example.
4. For play, select the existing installation in **Runner setup**, then supply authorized game files when requested. Review any origin or compatibility warnings before approving an integration.
5. Import a vehicle. Review the automatic donor, wheel fit, materials and moving parts. Resolve blocking findings.
6. Choose **Compile & Install** and then **Launch game**. Once in the world, use **F4 → Vehicle Spawner** to check registration, spawn a car and drive.

**Which file?** Choose [Vehicle-Forge-v0.1.0-alpha.1-Windows-x64.zip](https://github.com/zexrox/vehicle-forge/releases/download/v0.1.0-alpha.1/Vehicle-Forge-v0.1.0-alpha.1-Windows-x64.zip). GitHub’s Source code archives are for development. The screenshots use the included example in the matching source editor. The verified Windows package displays **Signed release**.

[Illustrated Quick Start](docs/QUICK_START.md) · [Studio guide](docs/WORKSPACE.md) · [Offline recovery](docs/GETTING_STARTED.md#offline-recovery) · [Alpha updates and repair](docs/STUDIO_UPDATES.md)

![Vehicle library with the included example, runner setup and Check for Updates](docs/screens/alpha-library.png)

## Supported runners

Evidence for title **1.0.2.1** describes specific configurations. A recognized executable or a successful package build alone cannot establish gameplay compatibility.

| Runner | Evidence and limits |
|---|---|
| VODKA 0.9.0 | Six independent add-ons beside 327 original identities in earlier gameplay checks. Keep the installer lock. |
| LARP More Better 0.8.1 | Six add-ons verified in earlier gameplay. Setup works without an existing `lmb.toml`. Standard x64 edition. |
| VODKA 0.9.2 | Discontinued legacy target. Experimental. Native mods prepared, startup and stream registration seen in an earlier run. Driving still needs confirmation. |
| LARP More Better 0.9.1 | Experimental. Private player and offline package checks completed. In-game behavior unconfirmed. |
| Darner | 2026.12.26.01 reached native startup with six add-ons. Choose the outer installation. |
| VODKA Continued | Detected. Experimental. [1.1.3 registration issue](https://github.com/zexrox/vise-forge/issues/24) remains open. |
| PascalVODKA | Experimental detection. Native gameplay unverified. |
| Tequila | Installation recognized. No general gameplay qualification. |
| Suspect | Structural discovery includes renamed and nested executables. Origin and gameplay require independent checks. |
| Adapted VODKA 0.7.2 | Historical paired Startup ABI 1 path only. |
| Incompatible builds | An unsupported architecture, confirmed checksum mismatch or missing required capability blocks that integration. |
| Other versions and forks | Studio inspects capabilities and architecture. Compatible variants may be offered experimentally. Local trust and publisher verification are separate. A confirmed mismatch blocks setup. |

See [original runner evidence](docs/ORIGINAL_RUNNERS.md) and [profile recovery](docs/RUNNER_PROFILES.md). Earlier validated profiles remain separate. Results do not certify every alpha combination.

### How add-ons load

The compiler uses a compatible donor for native movement and emits a separate vehicle identity, resources and catalog changes. On compatible installations Studio prefers the runner’s **mods folder**. Vise Forge mounts the generated resources and reads the startup document during loading. The original executable and game archive stay intact. A managed player and private startup archive remain available for profiles that need them. Legacy VISE profiles may require a separate authorized metadata export.

Studio reads executable and folder evidence before launch. It checks available publisher metadata, the selected title and runtime files. A local trust decision is scoped to the installation and remains distinct from publisher verification. Keep your original installer lock. You need no runner ZIP for normal folder selection.

Studio verifies [Vise Forge](https://github.com/zexrox/vise-forge/releases/tag/v0.9.10-forge.19) from the Windows bundle or retrieves the matching runtime for a source installation. The setup checks Direct3D 12 dependencies against the selected host, reuses suitable files and offers the applicable Microsoft package where supported. Once complete, compatible local caches and the bundled runtime can be reused offline. Missing dependencies may require internet access.

**Space planning** depends on the selected integration. The Python 3.12 starter can need about 113 MiB of downloads on first use, plus extracted libraries. In one two-car check, direct VODKA used 17 MiB before vehicles and 321 MiB afterward. The LMB private player with manufacturer libraries used 455 MiB before mods and 772 MiB afterward. Shared resources added about 76 MiB. A legacy private archive adds about 4.47 GiB per profile and may require NTFS hardlinks. Allow extra space for your models, builds, backups, updates and the game's shader cache.

## Prepare a vehicle

- **Geometry** · Drop a GLB or glTF with its external buffers and textures, or use the [GTA V reader](docs/GTA-V.md) for supported Legacy and Enhanced resources. Indexed triangle OBJ imports require normals and UVs. Supply authorized shared dictionaries from the matching edition.
- **Fit** · Compare compatible donors by wheelbase, track, doors and seat positions. Inspect the anchors and motion guides. Choose donor wheels or imported wheels with per-component fallback.
- **Materials and lighting** · Review paint variations, layered graphics, glass, reflectivity and emissive assignments in the [viewport](docs/MATERIAL_PREVIEW.md). Compare LODs, switch light groups and check supported adjustments in game.
- **Native behavior** · Review doors, occupants, steering, brakes, suspension, collisions, damage, handling and [optional engine sound](docs/ENGINE_SOUND.md). Source quality and donor capabilities limit animation and deformation. Studio approximates the game renderer.

See [model preparation and editor views](docs/ALPHA_GUIDE.md) for recognized names, component files, animation and common import problems.

## Privacy and troubleshooting

Studio processes imported vehicle models and textures locally. The import and update paths do not upload them to the development team. Initial setup, release discovery, optional content and dependency downloads contact their respective providers. Only share a report after reviewing it. See [network requests and troubleshooting](docs/ALPHA_GUIDE.md#privacy).

## Updates, support and removal

**Check for Updates** is on the home screen and under Help. Alpha users start on **Preview**. Choose Stable or enable optional background checks in **Settings → General**. Review the release notes and choose **Download & Install**. Studio verifies a signed manifest and starts the new version before switching. A failed start leaves the prior version active. Keep that folder for recovery. To migrate an older tester build, extract into a separate folder and reconnect the existing workspace. Preserve projects and settings and check the saved runner before playing.

**Something went wrong?** Open **Help → Export Diagnostic Report**. Review the summary and copy it or save a new JSON or text file. You decide whether to share it. Avoid sharing raw logs, game files or private models. For missing dependencies use **Settings → Advanced → Manage components**. For an incompatible runner, reconnect the original folder and review the exact message.

**Settings → Advanced → Installation and repair** separates application repair, runner repair, removal of an integration, package removal and uninstallation. Review the proposed items first. Modified and unrecognized files stay in place. Select other runner profiles individually. Projects, saves and unrelated mods are retained.

## Development

[Developer source ZIP](https://github.com/zexrox/vehicle-forge/archive/refs/heads/main.zip) · [Build guide](docs/BUILD.md) · [Linux offline editing](docs/LINUX.md) · [Starter source](tools/studio_entry.c) · [Encoder source](compiler/texture_dictionary/src/bin/vehicle-texture-encoder.rs) · [Binary provenance](docs/DISTRIBUTION.md)

<details>
<summary>Development progress and Studio overview</summary>

![Vehicle Forge development progress](docs/progress/dashboard.svg)

[Published dashboard](https://raw.githubusercontent.com/zexrox/vehicle-forge/refs/heads/progress-assets/dashboard.svg) · [Evidence](docs/progress/report.md) · [Studio overview](docs/screens/editor.png)

</details>

Thanks to **T3ddyGrahams**, **Qurt23**, **timorjay**, **Selene0623** and **sergiobuilds** for work on donor fitting, deformation, lighting, sound, rollback and cross-platform tools. See the [full credits](CREDITS.md).

## Contributions

Bug reports, compatibility results, code and documentation are welcome. Include the runner and SDK versions, reproduction steps and sanitized logs where possible.

- [Contributing and testing](CONTRIBUTING.md) · [Developer guide](docs/DEVELOPER.md)
- [Open issues](https://github.com/zexrox/vehicle-forge/issues) · [Roadmap](ROADMAP.md) · [Research tools](research/README.md)
- [Support](SUPPORT.md) · [Security](SECURITY.md) · [Community guidelines](CODE_OF_CONDUCT.md)

## License and credits

Vehicle Forge's original code is [GPL-3.0-only](LICENSE), copyright © 2026 zexrox. Vise Forge provides an MIT-licensed fork with separate [component terms](https://github.com/zexrox/vise-forge/blob/vise-forge/THIRD_PARTY_NOTICES.md) for the combined menu. See [third-party notices](THIRD_PARTY_NOTICES.md) and [credits](CREDITS.md), including SixNG and OpenRage.

**Kiri ’86 – Low poly model** by [Daniel Zhabotinsky](https://sketchfab.com/DanielZhabotinsky), [original model on Sketchfab](https://sketchfab.com/3d-models/kiri-86-low-poly-model-5c17c582ef9549798f694b660feea42a), licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The original GLB and embedded textures are unchanged. The Studio configuration and local native conversion are Vehicle Forge adaptations. See [asset details](examples/kiri86/README.md).

Independent community project with no affiliation with Rockstar Games, Take-Two Interactive or upstream VISE maintainers.
