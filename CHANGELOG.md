# Changelog

## v0.1.0-alpha.1 · First Public Alpha

### Added

- Windows x64 alpha package, versioned starter, signed update manifests, Preview and Stable channels, startup confirmation and a recoverable installation path.
- Application, runner and vehicle repair views. Local diagnostics can be previewed, copied or saved as JSON or text.
- Photo Studio, component inspection, material comparisons, lamp simulation and engine sound editing. The audio workflow builds on [#40](https://github.com/zexrox/vehicle-forge/pull/40).

### Changed

- Choose an installed runner by folder or executable. Setup separates local trust, available publisher evidence and compatibility.
- Prefer a lightweight startup catalogue on compatible profiles. Keep managed startup and existing approved installations available.

### Improved

- Expanded automatic donor selection and part grouping, including [Qurt23’s component catalog](https://github.com/zexrox/vehicle-forge/pull/41). Broader donor class qualification continues in [#36](https://github.com/zexrox/vehicle-forge/issues/36).
- Inspect imported paint variations, layered graphics, glass, hinges, seats and wheel assemblies. Preview and compiled-material checks remain separate.

### Fixed

- Preserve wheel details in lower tiers with the [contribution from sergiobuilds](https://github.com/zexrox/vehicle-forge/pull/42) alongside the existing envelope checks.
- Pass rear lamp and switch information through motion review. Improve recovery for missing maps, dark body panels and incomplete wheel previews.

### Performance

- Reuse verified dependencies, prepared resources and compatible caches. Keep a second large startup archive off supported direct profiles.
- Reuse scene uploads and reflection resources between camera movements.

### Compatibility

- Integrate Vise Forge 0.9.10-forge.19. Keep the original runner fallback. Inspect the selected Direct3D runtime and report missing files before launch.
- See the [runner matrix](README.md#supported-runners) for the limits of each configuration.

### Experimental features

- Inferred geometry, multi-part imports, shared lamp surfaces, optional synthesized sound and newly discovered runners need comparison with the source model on the chosen host.

### Known limitations

- An installation or a matching hash cannot establish gameplay compatibility. Shared lighting, moving glass, deformation, LOD transitions and very large assets still need model-specific evaluation.
- The package signature verifies Studio updates. Windows can still show an unknown publisher warning. See [security reporting](SECURITY.md).

### Detailed alpha changes

#### Studio materials, lighting and runner setup

- Edit paint, compatible shader roles and texture assignments, compare against the original and inspect the compiled result per LOD. Try different finishes on selected surfaces without changing the imported model.
- Compare daylight, HDR skies and wet roads, aim the sun with Shift + right drag and preview projected lights and animated signals. Camera drags leave the selection intact.
- Carry supported material controls and emitter poses into vehicle builds. Prevent a second colour conversion from shifting amber lamp surfaces toward red. Studio identifies preview effects that have no verified native mapping.
- Prepare standard LMB 0.8.1 from the installation root or bin, even alongside personal presets. A missing or changed original file now has a specific repair message and a retry action.

#### Original Darner and runner updates

- Prepare original Darner with Vise Forge and the shared private vehicle catalog. Detect the outer launcher, game location and settings, then isolate native files and session data.
- Display separate runner compatibility and setup status. Check unknown releases against supported official sources or independently obtained checksums before allowing setup.
- Recheck updated players in stages, keep installed packages and compatible caches, and restore the previous records on failure. Reject damaged direct installations instead of silently choosing a backup of the same executable.

#### Local runner discovery and workspace moves

- Recognize experimental and updated installations from local evidence. Show why a folder cannot be prepared and keep all launch checks in force.
- Separate moving, copying, starting empty and reopening a library. Review previous workspaces, verify relocated metadata and remove empty managed directories only after confirmation.
- Keep generated vehicle indexes, active project paths and private session checks aligned with the selected workspace. See [workspace recovery](docs/WORKSPACE.md#review-a-previous-location) and [runner scope](docs/RUNNER_PROFILES.md#recognition-and-compatibility).

## Source Developer Preview · Original runners and Vise Forge 0.9.10-forge.1

- Show the [shared Microsoft runtime terms](docs/MICROSOFT-RUNTIME.txt) once per Windows user before the encoder check or Vise Forge download. Reopen them under **Help → Microsoft runtime terms**.

- Use the matching [Vise Forge player archive](docs/RELEASE.md#vise-forge-player-distribution) on fresh supported originals. Verify its length, SHA-256, source manifest, notices and six components. Preserve existing player selections.
- Confirm spawning, entering, driving and exiting six independent add-ons on both original Windows hosts with 327 original identities preserved. Both C63 wheel modes, Urus, Fortuner, Schafter3 and Itali RSX were tested on title 1.0.2.1.
- Include only the pinned [Windows starter and Rust texture encoder](docs/DISTRIBUTION.md) as binary exceptions in the source ZIP. Keep matching source, dependency notices and rebuild instructions available. No developer toolchain is required for these two components.

- Add [experimental fixed-body donors](docs/MIXED_DONORS.md) from Qurt23. Keep model-specific handling overrides when reopening projects, reject incompatible seating and validate body, lamp and window ownership across levels of detail. Both hosts passed the group check. Detailed donor checks remain open.

- Keep the official VISE 0.9.7 fallback for readable startup data. It can reuse verified XML for an unchanged indexed installation, an authorized provider ZIP or a workspace export folder.
- Read the startup document through the [native file device](docs/ORIGINAL_RUNNERS.md#evidence-and-limits) without a manual XML export on the fork. Isolate official 0.9.10 experiments and show the active player in the library.

- Integrate Qurt23’s shared file and identity helpers for Studio and the runtime in `vehicle_runtime/core.py` (#39). Finished packages can be checked, installed and removed without importing the editor. Existing package and index formats remain compatible.
- Integrate Qurt23’s optional [engine sound](docs/ENGINE_SOUND.md) synthesis (#40) and a separate experimental player. The default installation keeps the native donor audio. In-game telemetry requires a separate developer setup and remains unverified.

- Prepare the two verified original Windows x64 programs, VODKA 0.9.0 and LARP More Better 0.8.1, with six verified runtime files. Stage the independent catalogue before title startup and serve resources through normal VISE streaming. Existing adapted profiles remain separate.
- Protect shared title files during play and remove temporary links on normal exit. Keep one independent startup archive per profile. Reject unsupported game volumes, changed inputs and unknown files.
- Save a named Play shortcut without editing the original launcher. Verify its installation each time, including after switching profiles in Studio. Full gameplay through this shortcut is pending.
- Use the original suspension frames and per-model wheel catalogue. Keep rolling surfaces separate from calipers and apply the checked visual wheel binding at every tier. Recompile to update older vehicles.
- Incorporate offline Linux Studio and encoder support from Selene0623 and T3ddyGrahams in #37. Native launch remains Windows-only.
- Keep an existing project linked when reinstalling the same verified package revision in the same profile.

- Show the offline editing option for recognized original runners without a supported game startup path. Verify the source bundle separately from native launch readiness.
- Recheck eligible local VISE components and launcher settings. Respect console budgets and monitor resolution. Isolate LMB settings and retain private preferences.
- Move the private player, save set, compact archive and verified compiler and VISE caches with managed workspace data. Reconfirm path-specific trust after migration.

- Keep small disconnected surfaces in fitted previews, use the compiler’s progressive reduction and wheel ownership, and preserve the source node for picking. Prepare fitted views off the UI thread.
- Report malformed archives, disconnected material and vertex streams and invalid scene hierarchies. Keep a readable high-detail variant when a sibling is truncated or belongs to another edition.
- Parse the model once per import step, decode packed geometry in batches and hash large files in chunks. Publish the editable project and converted model together.
- Protect unrelated files during package updates and removals. Check compressed startup entries before reuse and replace damaged cache data only after validating the new copy.

- Preserve Unicode model names when a manufacturer's spelling changes length across case variants. Use the same year formatting in Studio and compiled labels. Check conflicting add-on text keys even before a local library is connected to a runner.
- Check native wheel, brake and steering links at every compiled detail level. Detect reversed axles, off-axis pivots and calipers assigned to a rotating hub.
- Estimate collision overhang in the import report and compare inherited collision bounds with the compiled drawable at each detail level. Reject missing child links and inconsistent physics envelopes. Exact contacts still need gameplay checks.
- Compare prepared donor axle proportions and required joints in the import report while retaining the current selection. The comparison cannot qualify a new donor.
- Restore an intact local package left by an interrupted update through the existing version picker. Show the first blocking conflict directly and require review before recovery.
- Keep GTA V variants with different metadata selectable, resolve stream and data folders together and identify missing dictionary and handling references in the editable project.
- Reduce connected body surfaces progressively. Preserve separate sheets and small sections, and reject collapses that flatten or reverse a textured triangle. Lower tiers may cost more geometry. Native performance and transitions need comparison.
- Import indexed, triangulated OBJ geometry with explicit normals and UVs through the existing GLB project workflow. Unsupported material directives stop the import before a project is created.
- Use the effective glTF texture coordinate override in material review and UV baking. Report conflicting material hints without replacing explicit role choices.
- Check native startup metadata allocation for the proposed library before installing into a configured runner. Show the remaining space per area and keep the previous installation intact if the combined set cannot fit.
- Check local runner dependencies before prompting for VISE. If the installation is incomplete, show the affected files and offer folder selection directly.
- Distinguish an unsupported stock executable from a recognized adapted runner awaiting VISE setup. Runner setup now offers the appropriate next step immediately.
- Start Studio from an extracted Windows source ZIP with **VehicleForge.exe** or **Start Vehicle Forge.cmd**. Check installed Python and locked editor dependencies, verify missing downloads, reuse per-user caches and repair from **System**. Manual updates use a fresh folder.
- Keep developer-only runner builds separate from ordinary setup. Separate profile pairing, original resource consent and encoder verification.
- Prepare the pinned original VISE 0.9.7 player files on eligible VODKA 0.9.0 and LMB 0.8.1 hosts. Keep previous approved sets separate. Developer diagnostics are optional. Preserve launcher argument handling and the isolated LMB Play path.
- Verify and cache one source-pinned Windows x64 image encoder automatically. Preserve the developer source build and use authorized clear resources or XML exports with the image-only helper.
- Retry certificate validation with the Windows HTTPS client if Python cannot verify the official VISE server. Keep the same pinned length, SHA-256, component checks and pairing consent.
- Redesign the library, sidebar file drop, project editing, setup progress and recovery. Update Quick Start, compatibility evidence and development status.
- Convert supported Legacy and Enhanced YFT/YTD files with the built-in OPEN reader. Keep automatic archive discovery, edition and high-detail grouping, shared textures, wheels, materials, paint and editable projects.
- Reuse verified local compiler builds and recover pinned Python, editor and VISE downloads from an optional Offline folder.
- Improve source colour variations, native material family selection, texture slot isolation, packed maps, normals, texture encoding and geometry. Preserve source plates and lighting. Keep native wheels intact in donor mode. In imported mode select rims, tyres and brakes by component, revise axle fit, wheel motion and occupant alignment. Full visual and motion parity remains open.
- Add focused checks for profile isolation, incomplete inventories, player setup without diagnostics, cache use, launcher handoff and source export. Keep pure source and older private binary results separate.

## Earlier work · Guided setup, independent storage and experimental Deviant donor

- Shared GLB/glTF and GTA V lamp conversion preserves source light colors and channel assignments, qualifies neutral LED regions and improves dedicated DRL and reverse calibration. Full native light-state coverage remains open.
- Independent add-ons exclude inherited native license plate assemblies during startup, preserving imported plate meshes and stock vehicles. The corrected Enhanced Urus spawned successfully and the unwanted plate was absent in maintainer gameplay validation. Existing packages receive the policy on startup regeneration.

- First installation creates the selected runner's missing package library after confirmed preflight. Previously populated missing libraries remain protected.
- Launch Game reuses matching launcher player data and cache paths, preserves saved settings and protects divergent private saves. New runner binaries may require native pipeline preparation.
- Native preflight rejects inconsistent joint descriptor translations (PR #34). Per-owner chassis and selected panel deformation records are transferred per LOD during window remapping (PR #35); native damage validation remains open.

- Native driver and passenger reference poses with body scale and finger joints from locally prepared animation resources; captured poses remain separate from offline predictions.
- Editable native steering position and wheel plane orientation, with independent steering geometry bound to the rotating native joint across three LODs.
- Offline fixed-grip steering sequence preview and runtime-validated phase calculation from measured angle and range. Full motion blending, passenger heading and exact hand IK remain experimental research.

- Integrated local resource preparation builds and reuses the SixNG helper, validates META/XML and prepares donor references from the authorized title.
- New runner builds use early startup archive redirection across filesystems. Only the private 4.47 GiB packs.rpf is copied; unchanged GameData is read directly with original file protection.
- Standalone source ZIP setup, secure scoped Git trust, reset/recovery, actionable diagnostics and a [beginner Quick Start](docs/QUICK_START.md). Independent Windows VM setup, installation and startup staging passed using a read-only GameData share; new overlay gameplay remains pending.
- Experimental [Deviant donor](docs/DEVIANT.md) selectable in Studio, with automatic local reference preparation, explicit moving panels, donor-aware materials, lighting, handling and mixed startup registration. Contributor and combined compiler evidence is documented separately from native acceptance.

- Choose a single [workspace](docs/WORKSPACE.md#workspace-location) for projects, builds, installed packages, references and recovery data. Optional migration verifies copies before switching and offers explicit cleanup of obsolete copies while protecting original game files.
- Studio remembers the manual runner target and shows conflicts with the selected executable. Missing runner and isolated game bindings now have specific recovery instructions.
- [Runner compatibility](docs/RUNNER_PROFILES.md) covers VODKA 0.7.2 through 0.8.1 and experimental PascalVODKA. Gameplay was validated on 0.7.2 and 0.8.1. Other revisions have narrower evidence.
- Startup staging detects changed package stores. A cross-drive switch keeps the live VFS swap on the runner volume.

## v0.1.0-dev.1 · Developer Preview

Desktop import, automatic wheel detection, material tools, three detail tiers, local package installation and per-vehicle handling.

Separated compilation from startup XML validation. Added a previewable support report and binary origin checks. Removed the unused image codec dependency. See [version scope, installation and recovery](docs/RELEASE.md).
