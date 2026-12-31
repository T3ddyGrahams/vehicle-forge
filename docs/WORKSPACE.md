# Vehicle Forge Studio guide

The screenshots come from the synthetic example running in the editor. They depict the source viewport and local diagnostics. No gameplay capture is included.

![Vehicle library and sidebar drop area](screens/alpha-library.png)

## Vehicle library

An empty library offers an interactive Kiri ’86 example. Choose **Open project** for existing work, **New project** for a guided session or **Import vehicle** for model and archive import. **File → Welcome** returns to the library. Use **Resume editing** to return to the open document.

Search by name, ID or source. Filter for recent projects, installed vehicles, GLB/glTF, GTA V or compiled packages. Sort by modification time, name or source. Saved projects can have a local thumbnail. Older conversions may show GTA V without an edition.

- **Project** identifies editable source. **Compiled** and **Installed** match a local build or the active runner's package by model ID. The badge cannot tell whether edits made since the last build have been compiled.
- Select an editable row to open or recompile it. For an installed package without source, locate the original project to edit it. **Show files** opens the installed folder when present.
- **Installed vehicles** filters the library for the selected runner. The list includes pending removals until startup is rebuilt.

### Studio application data

Studio uses `%LOCALAPPDATA%\VehicleForge` for local application data, including the Qt shader cache in `cache\qtshadercache-*`. On startup, Studio moves recognized shader cache directories or nonconflicting cache files from the former `%LOCALAPPDATA%\Vehicle Forge\cache` location. Existing destination files, linked folders, locked files and unrelated data are retained. Empty legacy directories are removed when possible. Qt may regenerate missing cache entries as needed. Shader caching stays enabled, and existing Studio settings and configured project library locations continue to work.

### Recover settings or a missing workspace

Moving files in Explorer does not change Studio's saved paths. If you moved the entire workspace back to `%LOCALAPPDATA%\VehicleForge`, choose **Settings → Workspace → Reset to Default → Save → Open existing workspace**. Studio checks for a returned installation folder and repairs managed project sources and resource paths when it finds the corresponding local files. Keep the hidden installation folders inside Builds. Do not mix multiple workspaces in one folder.

For a fresh configuration, choose **Settings → Diagnostics → Reset Studio configuration**. This works even when the previous drive is missing. Select a managed folder to inspect its location or open it. Review the file list before **Reset and reopen setup**.

- Preferences, recent files and panel layout reset. **Restore default workspace and library locations** also clears saved external workspace choices and legacy project and package locations. External workspaces stay intact and can be reopened later.
- **Reset runner selection and remove local game bindings** is optional. Close runners first. Studio preserves the runner installations, approved fingerprints, projects, packages, prepared resources and original game files. Prepare or select the modded game environment before launching.
- Optional cleanup permanently removes only the listed generated Qt shader files and temporary Studio job files. It does not recursively delete folders or touch runner pipeline caches. Locked or changed files are skipped.
- Settings backups are private and stored under `%LOCALAPPDATA%\VehicleForge\ResetBackups`. Changed project and reference metadata is backed up beside the originals. Do not share backups. Reopen projects from the library after recovery.

### Workspace location

Go to **Settings → Workspace**. Type a full local folder path or use **Browse…**. Close the game and finish other Studio jobs before switching. Click **Save** to see the actions available for that folder. **Cancel** leaves the current settings and files unchanged.

- **Move existing workspace…** stages the managed files in an empty folder, verifies them and switches the saved location. Review the old location separately. **Keep originals** is the default. Only **Remove verified copies** authorizes deletion.
- **Copy and keep originals** makes the same verified copy and skips cleanup. Both operations check free space. If interrupted before activation, the previous selection remains active. Leave any incomplete folder untouched and try another empty location.
- **Use an empty workspace** initializes a new library without copying. Prepare resources before building there.
- **Open existing workspace** selects a previously used folder or a manually moved workspace root containing **Projects** and **Builds**. Keep the hidden installation directories inside Builds. Studio reuses files in place and backs up changed path metadata beside the originals. Do not select the Projects subfolder. Two copies of the same workspace with the same installation ID cannot both be active profiles. For a separate copy use **Copy and keep originals** with an empty folder.
- Studio stores the selection in `%LOCALAPPDATA%\VehicleForge\workspace-v1.json`, outside the installation. Keep this file when updating or reinstalling. **Reset to Default** explicitly selects the AppData workspace with its original library and package settings. Switching does not merge or synchronize files.
- Studio updates recent paths and follows a copied open project to its verified destination. Saving a project that still belongs to another managed library prompts for a new location. External GLB, glTF and game inputs stay where they were. Keep them accessible. Recent files can include external projects.
- If the drive disconnects, reconnect it or explicitly select another saved workspace. Studio never substitutes an empty default for missing storage. **Launch Game** restages changed package sets before launching. Switching does not compile vehicles.

| Folder | Contents |
| --- | --- |
| `Projects` | Saved projects, imported source packages and GTA V conversions |
| `Builds` | Verified builds, reports and separate installed sets under `.vf-installed-<id>` |
| `GameData`, `References`, `Compression` | Local resource profiles, prepared inputs, reference data and startup compression cache |
| `Jobs`, `Logs`, `error.log` | Job files, build and Studio session diagnostics |
| `Thumbnails`, `Recovery`, `restore-*` | Previews, autosaves and startup rollback copies |
| `Compiler`, `VISE`, `Studio/wheels` | Verified compiler, VISE cache and editor download archives. Setup checks hashes before reuse. |
| `RunnerSessions`, `GameEnvironments` | Private player files, per-runner data and compact startup copies. Reconfirm moved executables before use. |
| `RunnerSources`, `RunnerBuilds`, `ToolBuilds` | Runner downloads and optional source builds follow the workspace. ToolBuilds is a legacy folder. Approvals remain local and path-bound. |

Use **Preferences > Workspace > Review storage** to inspect file sizes in the selected workspace. Shared files and linked paths are excluded. Compare archives reads matching-size private archives and reports byte-identical copies. Separate runners can write different startup data, so keep both copies. Cross-volume game views stay beside GameData on a compatible hardlink volume and are outside the workspace total.

**Clear cache** lists verified startup compression files and the estimated space they occupy. It requires confirmation and checks the selected workspace and each file again. It leaves shader caches, saves, projects, builds and installed packages alone. Recreating the startup cache takes additional time.

Recompiling unchanged inputs reuses a complete verified build. Changing the source, external textures, settings, donor data or compiler can create another version. Successful builds keep the final native resources, placement data and reports. The compiler discards intermediate LODs and texture conversions. The installed copy is independent. A real update keeps a verified previous version for recovery. Estimates for a new build include temporary working space. Actual requirements vary with texture resolution and geometry.

If interrupted while copying a private startup archive, repeat preparation for the same runner. Studio verifies the recorded file identity and copied bytes before resuming. Unrecognized or changed files are left in place.

The installed Python runtime, its verification archive and the installed editor libraries stay in the per-user Studio installation. This lets you reopen Settings even with the workspace disconnected. Studio never imports Python packages directly from a workspace. Completed wheel downloads follow the selected workspace on move or copy. Verified previous downloads can seed an empty cache. Old copies remain until you choose to remove them.

### Review a previous location

Use **Preferences → Workspace → Review storage… → Previous workspace…** after an earlier migration. Select the previous folder. Read the file list and reasons in **Show Details**. Cancel or choose **Keep originals** to leave it untouched. Close open projects and the game before retrying incomplete cleanup.

Studio checks the selected workspace marker, active paths, source and destination identities and file content twice, including under the library lock. For project and resource metadata it also accepts the exact path updates made by Studio. It regenerates the installed vehicle catalogue and menu index from the destination packages. It removes only verified copies and then tries to remove empty managed directories from the bottom up. The old root remains. Reported bytes reflect logical file lengths. Allocation, compression and concurrent activity affect the change in free space.

Keep originals, backups, external sources, changed files, links and unknown files. A disconnected drive, a changed selection or a busy game can prevent cleanup. Private game views, runner copies, saves, settings and shader caches remain available for recovery. Open Runner setup after moving a private player to confirm its new location. Startup sessions and authorization records cannot be transferred between paths.

In the default application folder, `workspace-v1.json` locates the active storage and `library.lock` coordinates writes. `Studio` retains verified editor code and runtime recovery files. `cache/qtshadercache-*` is Qt's machine-local graphics cache and can reappear when the editor draws. Preferences, runner identities and local security bindings also stay on this PC. Generated projects, vehicle builds, compiler downloads, prepared references, resource profiles and working caches use the selected workspace. A previous location can also hold rollback data or files specifically listed in the review.

Some folders appear only after first use. Legacy installs keep their existing layout until copied. Keep the workspace private. Generated files may contain game resources or local paths.

### Package status and install review

**Installed** is the local library. **Staged** is the provider snapshot prepared for startup. **Active session** means that a Studio-launched process with the recorded creation time is still running with that snapshot. It does not prove native registration, spawning or driving. Externally started sessions have no Studio launch record. Use **Refresh session status** after closing a runner.

**Launch Game** is available beside **Compile & Install** and on the welcome screen. It launches the selected compatible profile using the existing ABI and component checks. If startup revisions differ, Studio stages the installed package set first. An existing runner process blocks a duplicate launch. Unsaved source edits stay open while the game uses the installed set. No vehicle compilation is performed by Launch Game.

Close the runner before changing packages. Pending install, update and removal compare installed manifests against the staged snapshot, including resource hashes. Rebuild startup and restart to apply changes. Older snapshots without revisions require one rebuild for exact comparison.

**Compile & Install** and cross-profile installation both check the selected profile, dependencies and installed revisions before changing the library. An update from the same project with a matching receipt can proceed without a dialog. Unlinked replacements, warnings and launcher integration require a decision. A blocking conflict stops the operation. Give the project another ID if both vehicles should coexist. Use **Build → Restore previous vehicle** to reinstall a verified backup. Builds and version backups use local disk space. Source edits and previously installed files remain separate.

If Windows stopped during an update, close the game. Choose **Build → Restore previous vehicle** in the affected runner profile. Select **Interrupted installation** and check the vehicle, version and profile before confirming. Studio verifies the previous package and the current library again. If a valid newer installation exists, Studio keeps that version in history before restoring the older one. Check the startup status before relaunching. An already running game needs to be closed and relaunched to pick up changes.

Recovery needs the intact prior folder. When no such entry appears or validation reports damaged or extra files, keep the folder and check your workspace backup. Studio does not repair corrupt native resources. Unrelated projects stay in place. This workflow covers local packages in the selected workspace. There is no installer for downloaded third-party binaries.

## Open, import and inspect

Drop a local file or folder on Studio or the library's **Drop vehicle here** target. GLB/glTF and the [built-in GTA V reader](GTA-V.md) work offline once the editor is ready. Existing converted projects can be opened with their converted resources.

Open examples/kiri86/kiri86.vehicle or select the example in the empty library. To author a new vehicle, start with Import vehicle. Use glTF 2.0 surfaces with valid position accessors. For external glTF keep the single buffer and supported textures beneath the model file's directory. Local relative URIs can use spaces encoded as %20 and dot segments that stay inside that directory. Move or re-export dependencies into the model directory if they are outside it or reachable only via a symlink or junction. Export uncompressed triangles when the source depends on unavailable extensions. Retain the source separately before repair.

Drag in the viewport to orbit, scroll to zoom and use **Frame vehicle** to recover framing. Use the hierarchy to isolate body parts. Check forward direction using wheel labels and the measured axles. An automatic correction requires sufficient evidence. If labels disagree, assign corners and review the result. Inspect the dimensions in source units before interpreting physical size.

![Kiri ’86 in the source preview](screens/editor.png)

## Edit a vehicle

The left rail switches editors. Open the **Scene** tree to filter, select or hide parts. The right inspector follows the active editor. At narrow widths the icons stay available and the title above the inspector identifies the current section. Use **Ctrl+Alt+H** for the hierarchy. Use **Ctrl+,** to change settings without closing the project. **F1** opens editor help.

| Task | Where to start |
| --- | --- |
| Review the import and choose a fit | **Overview** and **Donor Vehicle**. Compare the original with the fitted shape and available donor data. Check any estimated dimensions before applying. |
| Inspect meshes or detail levels | **Import & Geometry** and the LOD control on the status bar |
| Change paint, finish, textures or decals | [Materials](MATERIAL_PREVIEW.md#edit-a-finish) |
| Try a combination of lights | [Lighting](MATERIAL_PREVIEW.md#check-light-groups) |
| Check tyres, brakes and axle alignment | **Wheels & Suspension** |
| Adjust a seat or inspect headroom | **Interior & Seats** |
| Preview a door, hood or tailgate | **Doors & Panels** |
| Review panes and contact geometry | **Windows & Glass** and **Damage & Collision** |
| Choose handling or a sound independently | **Physics & Handling** and [Engine Sound](ENGINE_SOUND.md) |
| Prepare a playable package | **Build & Install**. Use **Ctrl+J** for the detailed log. |

### Door and seat previews

In **Doors & Panels → Motion**, move each available part separately or cycle the group. **Travel** changes the simulated limits and hinge direction. Use **Pivot** to inspect the mounting point. Only supported assignments and validated pivot edits go to the compiler. Opening limits and alternative hinges are Studio experiments. The donor still controls motion in the game.

In **Interior & Seats**, pick a seat and switch between **Cabin**, **Eyes**, **Exterior** and the **Cutaway** option. **Position** adjusts seat anchors. A rear-seat trial stays in the preview until **Use position** confirms a supported fit. **Mannequin** adjusts the preview body and grip. **Check clearances** measures static distances on available geometry. The pose, body size and clearance guides are for inspection. Check the actual animation in the game.

## Viewport modes

See [Material and lighting preview](MATERIAL_PREVIEW.md) for surface editing, scene controls, lamp simulation and compiled shader inspection.

Use the shading control above the viewport. In a narrow window open **Viewport options**. Changes here affect the preview only.

| Mode | What to inspect |
| --- | --- |
| Lit (default) | Base color, UVs, normal maps, metallic and roughness channels, alpha and emission. Toggle **Emission** to compare surfaces. |
| Solid | Neutral gray geometry, silhouette and shading continuity. |
| Wireframe | Triangle edges and mesh density. The anchor editor also offers X-ray. |

**Selection Style** beside the shading controls applies to selected surfaces only. **Wireframe Overlay** (default) draws edges over the material. **Outline Only** traces visible silhouettes. **Solid Highlight** restores the classic tint. Studio remembers the choice across projects. Changing it leaves vehicle data and unsaved edits alone.

Click a mesh in the viewport or choose meshes and materials in the hierarchy. Ctrl-click toggles individual entries. Shift-click selects a range in the hierarchy. Click empty space to clear the selection. Orbiting, panning, zooming and interrupted clicks preserve selection. Shift + right drag moves the sun. In Lighting, picking still targets the active surface or island. Assigned emission and transform guides have their own controls.

The editor uses studio reflections and a soft contact shadow. It approximates native rendering and cannot predict every in-game shader or dynamic lamp response. Fitted LOD views are estimates. Check all three compiled tiers in the target environment.

The fitted views keep the source node and visible primitive for selection. Medium and Distant reduce connected faces progressively in the fitted coordinate system. Wheels use their own hub as the origin. Disconnected trim and separate UV islands remain distinct. Native-only fallback components and special handling of dynamic lights, steering, moving panels and glass can change final counts. Source view remains available while troubleshooting a fit.

PNG and JPEG maps use the source UV assignments. The preview limits each image to 4096 pixels per side or the GPU limit, whichever is smaller, and budgets 512 MiB for preview textures. Missing maps, unsupported KTX2 images or unusable UVs can leave only material factors visible. Open **Texture log** for details. Changes to watched external images reload locally. Use **Materials → Texture maps** to replace an embedded image without changing the source. Supply matching dictionaries and reimport to recover missing GTA V shared maps.

Drag panel dividers to resize navigation, hierarchy, properties and output. **F11** toggles the side panels, **Ctrl+J** toggles output and **View → Reset layout** resets the panel layout.

### Source input and texture budgets

Studio reads geometry into memory and assembles three native LODs. A GLB, glTF document or external geometry buffer can be up to 1 GiB per file. The loader also caps a scene at 100,000 nodes, 200,000 accessors and 10 million rows per accessor because accessors expand into in-memory values. Simplify the geometry or split unusually large accessors in your modeling tool if you reach these bounds.

An encoded texture can be up to 272 MiB. This allows near-uncompressed 8K RGBA textures with container overhead. The decoded budget stays at 64 Mi pixels per image with neither dimension above 16,384. Resize larger textures or use separate maps for distinct surfaces. The source-exchange package keeps its separate 1 GiB total and 4,096-file limits. These are input safeguards. Native LOD and resource validation still applies independently.

## Inspect import diagnostics and geometry

Use Import diagnostics to review severity and confidence. Repair only understood findings. Compatibility Mode prioritizes a compatible native hierarchy. It cannot supply missing source geometry or prove that a new skeleton works. Return to the original project to compare changes. Blocking findings prevent compilation. In **Import & Geometry**, isolate selected meshes and check scale and orientation. Check all three native tiers in LODs, including visible transitions in an authorized session.

## Materials and components

Choose Materials and inspect assignments for paint, reflective accents, glass, rubber, interior and lights. Check the underlying texture and UVs before overriding a classification. The source viewport approximates shading. Validate final reflections and night lighting separately.

For breakable glass on the Phoenix template, assign the glass material to separate panes. A single mesh can contain several disconnected panes. Forge compares fitted glass surfaces to the front, rear and two front door window positions at each detail level. It keeps the donor shatter maps for matching panes. This is an approximate fit and needs in-game validation.

If a window has no unique match, the build warns and keeps the visible geometry without a breakable window link for that pane. Rebuild older packages from source if preflight reports an invalid glass section or joint.

Check inherited parts and dependencies in **Import & Geometry**. Keep a compatible primary skeleton and inspect wheel, brake and seat anchors relative to the body. Removing a visible part can remove a required association. Use **Wheels & Suspension**, the skeleton tools and **Interior & Seats** for inspection. Enable **Show Occupants** for driver and passenger guides scaled to the vehicle. They follow anchor movement and rotation through the body. A missing anchor is indicated separately. Enable **Compile native occupant anchors** to transfer edited front seat and steering targets into supported native donor skeletons. **Detect steering target** uses identifiable steering geometry; ambiguous wheels can be positioned manually. **Read native pose** uses the optional local observer and an exact matching installed build to show actual captured joints in orange, the observed steering center in green and edit targets in blue. Studio defaults to a recorded native driving pose and automatically loads matching local captures when opening Interior & Seats. Stationary and latest samples are selectable. When either front occupant has no live capture, Studio can use a locally prepared native reference animation for the selected layout, including the driver steering reference and finger joints. Its orange skeleton follows the editable seat anchor and actual compiler fit while keeping the authentic animation heading. Reference body proportions use the native default outfit scale when the generated cache includes it; refresh older caches with the local preparation helper. Native seat/steering mover adjustments and animation/IK can still change runtime placement. Select **Offline fixed-grip animation** to scrub the locally prepared native steering sequence using the phase slider; its samples are animation references. The angle-to-phase calculation was validated against sampled runtime graph inputs; the complete input selection, blending and IK are still unverified. The optional **Steering plane normal** sets a source-space plane direction; leave it empty for automatic orientation. Unsupported or unprepared layouts retain an estimated guide and are identified in the status. See [offline passenger preparation](../research/OCCUPANT_POSITIONING.md#offline-passenger-reference-animations). Moving or rotating a seat moves its single orange skeleton; edited native poses are previews until recompiled and measured again. If no capture is available, seat anchors remain editable; simplified skeletons can be explicitly selected through **Estimated editing guides**. The observer can retain separate driver and passenger samples and display measured finger joints when available. Front passenger XYZ translation has been measured on two donor layouts. A uniquely recognized, separately modeled steering wheel can bind to the native steering joint when native occupant anchors are enabled. Seat yaw is preview-only: experimental leaf and mover rotations did not change animated passenger heading. Native steering joint rotation was observed in gameplay, and steering bindings were structurally verified across all three LODs. Exact animated hand contact and broader visual validation remain open. See [occupant positioning research](../research/OCCUPANT_POSITIONING.md).

In **Lighting**, use **Surface** for visible materials and **Position** for native anchors. **Projection** changes the road preview. Select a marker or list entry, drag an axis or plane, or edit XYZ. Headlamps also support yaw and pitch. Mirror edits only when both sides should change. Use undo, redo or reset to automatic before saving and recompiling. See [native results and limits](LIGHTING.md#native-results-and-limits) for shared beam origins and unverified controls.

## Identity and handling

Use Overview to set manufacturer, display name, model, optional year, author, license and version. The internal ID controls model identity. Use a unique lowercase identifier. A descriptive class label does not change physics. Save a duplicate before changing identity. A native collision check requires the prepared stock index.

Enable independent handling only for a compatible template. The following raw ranges are the current compiler guards in compiler/handling_catalog.py. The center column is the template reference. These are not universal physical limits.

| Raw field | Reference | Allowed range |
| --- | ---: | ---: |
| fMass | 1660 | 1200–2100 |
| fBrakeForce | 0.375 | 0.1875–0.75 |
| fSteeringLock | 0.725 | 0.35–0.725 |
| fEngineInertia | 0.165 | 0.165–1 |
| fSuspensionRaise | 0.02 | 0–0.05 |

Engine inertia is not a top-speed setting. Do not infer units from the labels. Compare one parameter at a time using a repeated route, initial speed, braking point and vehicle state. Retain a baseline run, record motion and check the unchanged template.

## Build and install

Use **Tools → Validate project** for offline checks. Under **Build & Install**, check prerequisites to inspect local references, the encoder and the current project. **Output** shows diagnostics and progress. Keep the game closed during installation and removal. Studio stages changed package sets automatically. If this fails after a library change, use **Build → Check game startup** and verify the resulting list in a fresh session.

A new build may offer **Set up vehicle compiler**. See [requirements](BUILD.md). **System** in the library separates the nine editor checks from optional tools. **Show details** displays requirements and error details.

### Runner selection

Use **Runner setup** → **Select runner folder…** to point to a supported original installation. Studio checks the selected folder. It compares available official metadata and asks for local trust when origin cannot be verified. Missing verification is distinct from a known integrity mismatch. Existing users need no installation archive. **More options** shows the direct method when supported and the separate working folder when available. See [runner compatibility](RUNNER_PROFILES.md). Use **Change runner folder** to switch. A missing or incompatible runner leaves editing available. Review inline permission for the original game directory, then finish preparation. Never overwrite unrelated plugins or transfer approvals.

Use **Compile & Install** and confirm the target. After the package has been staged, use **Launch Game** or a [saved Play shortcut](PERSISTENT_PLAY.md). Check installed vehicles after reconnecting a drive. A removed package should disappear on the next prepared session.
## Save diagnostics and choose what to share

**Import diagnostics → Save detailed diagnostics locally** writes the full import report to a new JSON file. It may contain local paths, model or material names, and detailed findings. Review it before sharing. **Sanitized support report** previews a separate summary for issue reports. Studio does not send either report.

Use Vehicle Forge → Preview support report. Review the JSON before saving a new file. Only known host labels, adapter state, issue levels and fixed event categories can appear. Custom names, raw messages, paths, credentials and model data are omitted. Classification by keyword can be approximate. Add the precise synthetic reproduction steps by hand. Raw build logs remain private.

For setup and recovery see [resource preparation](RESOURCES.md) and [release notes](RELEASE.md).

On first startup Studio creates only application settings and lightweight runner profile metadata. Default Projects, Builds and Installed folders are initialized when needed. A custom workspace receives all new projects, packages, prepared resources, runner builds, and Studio job output. New runner sessions keep their private startup snapshot under RunnerSessions in that workspace. Launch Game can reuse a matching verified VODKA launcher’s existing player data, preferences and cache directories, publishing only a verified managed add-on provider there. The launcher’s saves stay authoritative and a previously shared profile cannot silently fall back to private saves when the launcher storage becomes unavailable. If no matching launcher configuration exists, the session uses its private data and cache. Changing workspace does not duplicate or move existing sessions. The compact modded game environment must be on the original game files volume so its protected shared references work.

## Startup capacity

A runner loads its installed add-ons together. On a bound profile, install review measures the proposed native metadata with the same allocator used at launch. An update replaces the previous model in the calculation. The two remaining byte counts belong to different areas and cannot be added to predict a vehicle count. Allocation and compaction depend on the complete set.

If the set is too large, remove a vehicle from that profile or use a different configured library. Keep its editable project or build to reinstall later. Free disk space alone cannot enlarge the native metadata allocation. The installer repeats the check under the library lock before copying vehicles. Removal is still available. Unbound libraries are checked when staged. Compression, file integrity and final native registration are separate checks.
