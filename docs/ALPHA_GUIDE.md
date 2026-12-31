# From source model to installed vehicle

[Install Studio](GETTING_STARTED.md) · [Quick Start](QUICK_START.md) · [Runner evidence](../README.md#supported-runners) · [Recovery](STUDIO_UPDATES.md)

## Prepare the model

Use **Import** and keep a copy of the complete original. A self-contained GLB is the simplest exchange format. For glTF, include the referenced buffers and images with matching relative paths. For indexed triangle OBJ, supply UVs and vertex normals. Convert unsupported material directives in your authoring tool first. For [GTA V Legacy or Enhanced](GTA-V.md), keep related fragments, high-detail resources, dictionaries and metadata together. Use only inputs you have permission to process.

For loose parts, keep a consistent origin, scale and orientation. Supply a complete base vehicle. Verify which parts Studio groups with it before saving. A spoiler, trim option or alternate bumper from a tuning archive can be a separate option. Avoid merging every variant into the same body. Preserve named nodes and their local transforms. Check dimensions in metres.

![Kiri geometry and component selection](screens/geometry.png)

### Give the importer useful evidence

These names are examples of recognized patterns. Geometry, material roles, placement, hierarchy and your explicit assignments also matter. No single name guarantees native behavior.

| Part | Recommended preparation |
|---|---|
| Body and panels | Parent children under the part that moves. Keep doors separate, for example `door_dside_f`, `door_lf`, `door_fl` or `front_left_door`. Check hinges and opening direction. |
| Hood and rear closures | `bonnet` or `hood`, `boot`, `trunk`, `hatch`, `liftgate` or `tailgate`. Keep panel trim, glass and attached lamps with the correct parent. |
| Glass | Split `windscreen`, `rear_window` and side panes such as `window_lf` and `window_rr` from opaque frames. Give panes their own glass material. Avoid duplicate overlapping panes. |
| Wheels and brakes | Keep rims and tires concentric. Use hub nodes such as `wheel_lf` and `wheel_lr`. Separate rotating discs from fixed calipers. Check the right-side wheel face, tire radius and axle positions. |
| Cabin | Supply seat anchors such as `seat_dside_f` and `seat_pside_f`, plus a separate `steeringwheel`. Inspect headroom, wheel pivot and entry paths. |
| Lamps | Separate lens, reflector and emissive regions. Patterns include `headlight_l`, `headlight_r` and `indicator_lf`. Preserve original masks, vertex colors and UV channels on shared strips. |
| Surfaces | Use meaningful roles such as paint, glass, chrome, metal or tire. Keep original diffuse, normal, mask and detail maps. Match the dictionary edition. Do not bake light into the entire body. |
| Levels of detail | Keep corresponding parts aligned across tiers, with consistent material roles. Inspect each available tier in the editor and review simplification warnings. |

See the [panel resolver](../compiler/articulation.py), [material preview](MATERIAL_PREVIEW.md), [lighting editor](LIGHTING.md) and [mixed donor guide](MIXED_DONORS.md) for implementation details.

## Review and compile

1. Compare donor layout, wheelbase, track and seats. A strong match is a starting point. Inspect low-confidence anchors and correct them before compiling.
2. Select the intended paint variation. Check clear coat, metal, glass and decals under more than one environment. Inspect layered graphics and transparency on both sides.
3. Preview lamps independently and together. Check the moving assembly and its attachment. Native switching, road projection and shared channels need separate checks in the game.
4. Choose the [engine sound](ENGINE_SOUND.md). Keep the donor sound for a baseline. External media tools are optional. Studio does not include FFmpeg.
5. Save the project. Compile a package or use **Compile & Install** with an approved runner. If startup preparation is pending, finish it before starting the game. Use **Launch game** for the selected profile.

| Fit | Paint |
|---|---|
| ![Compare donor measurements](screens/donor.png) | ![Edit paint on Kiri](screens/paint.png) |
| **Lamps** | **Sound** |
| ![Inspect lighting](screens/lights.png) | ![Choose engine sound](screens/audio.png) |

![Compile and install controls](screens/install.png)

## When something looks wrong

| Symptom | Next step |
|---|---|
| No suitable runner | Choose the complete installation, rescan or select the executable. Verify the x64 edition. Launchers and update helpers cannot host the integration. Preserve installer locks. |
| Unverified origin or changed checksum | Check the publisher and exact file. A missing official hash permits an informed local trust decision. A confirmed mismatch requires restoring the intended installation. |
| Runtime or Direct3D error | Review **Runner setup** and repair the reported dependency. Check the host's D3D12 requirements and driver. Keep the runner's matched libraries together. |
| Missing texture or black patch | Restore the correct dictionary, verify UVs, alpha, normals and variation, then reimport a copy. Keep the current project until edits are compared. Runtime display textures can lack a static image. |
| Large dictionary rejected | Inspect the reported resource, decoded size and available memory. Remove unrelated archives or export a smaller authorized set. Splitting a ZIP cannot fix a single oversized resource. |
| Missing part or wheel | Check the base model and hierarchy, review attachment candidates and wheel mode. Distinguish caliper geometry from the wheel. Try donor wheels as a control. |
| Unexpected light or motion | Check each surface, its assignment, pivot and parent. A combined signal may share a channel. Detection alone cannot confirm correct projection, breakage or panel motion. |
| Vehicle missing after startup | Verify the selected installation, installed package list, startup snapshot and runtime. Reopen through Studio. A visible menu entry alone is insufficient evidence of registration. |
| Update stopped or files changed | Leave the old folder intact. Inspect **Repair** and the signature error. Retry with disk space and a good connection. Recover into a fresh folder if required. |
| Windows warns about a download | Stop and inspect the filename, source and hash. An unknown publisher warning differs from a malware detection. Leave protection enabled. See [security reporting](../SECURITY.md). |

Use **Installed vehicles** to remove individual packages and refresh startup. Preserve your projects and workspace. For manual application upgrades, repair or removal see [Studio updates](STUDIO_UPDATES.md). For help, preview and redact a diagnostic export before sharing it voluntarily. Never post raw game files or proprietary models.
