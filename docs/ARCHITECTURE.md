# Data flow

### Startup data

On the direct route a lightweight [session catalogue](../vehicle_runtime/catalogue.py) supplies the selected profile at startup. The managed archive fallback prepares a private `packs.rpf` when required. The runtime validates all 327 original records and adds private model identities. The selected VFS plugin mounts the registered streams. The menu presents those models. Each [original-runner profile](ORIGINAL_RUNNERS.md) selects one startup method.

- **VISE 0.9.7 (fallback)** — [Startup assembly](../vehicle_runtime/startup.py) checks the original changeset ID and all seven ordered entries against the approved document. It redirects the handling path to a catalogue extended from `data.rpf` when required, then appends three streaming declarations per vehicle. VISE serves the complete file. Catalogue and menu data alone cannot supply the other entries.
- **Vise Forge (default)** — [Patch generation](../vehicle_runtime/layered_startup.py) checks the build and exact `common.rpf` before writing `vehicles.vpatch.json`. On the first request the fork opens the stock document through the original file device, reads it sequentially to the reported size and closes the handle. A failed or incomplete read cannot produce a successful merge. The patch redirects the handling filename when needed and adds three fragment declarations per vehicle. All required operations must succeed. The local merged document is derived at runtime. Studio needs no prior XML export. Official 0.9.10 trial profiles stay blocked.

The [runtime helpers](../vehicle_runtime/core.py) keep package operations independent of Qt. Neither startup method adds a protected reader. See [verified inputs](RESOURCES.md#protected-startup-file) and [parser coverage](ORIGINAL_RUNNERS.md#evidence-and-limits).

### Source preview

[VehicleForge.exe](WINDOWS_ENTRY.md) opens the setup command file. That file and `tools/bootstrap.py` verify the interpreter and locked wheels independently of Qt's runner setup. Editor, external Play and compilation workers need the same private import path. `studio/launch_site.py` forwards that path when supplied. `tools/setup_sources.py` caches a verified encoder by source and target. `tools/reader_policy.py` keeps the optional external reader disabled. The independent Python reader handles the supported OPEN GTA V layouts directly.

A selected local folder is the boundary for new runner discovery. The [original player](ORIGINAL_RUNNERS.md) verifies the executable digest, inventory and [VISE files](RUNNER_PROFILES.md#player-files). Approval is scoped to this copy and title. Preparation writes the expanded native catalogue into an independent startup archive before the first title read. The original executable sees a regular game folder. Official VISE streams the prepared add-on resources. The menu index lists the installed models separately.

The original path uses ABI 0. It has no runtime delta, custom host, source repository or observer dependency. Older adapted profiles still require their own callback and approval. An opt-in developer build remains isolated. [Play](PERSISTENT_PLAY.md) verifies the selected profile again before launch.

### Workspace resolution

`compiler/workspace_paths.py` resolves the active root from `%LOCALAPPDATA%/VehicleForge/workspace-v1.json`. The default retains legacy project and package mappings. A custom root must contain its matching install generation and project folder. Studio and worker processes share the selector. Qt cache, preferences, runner bindings, installation security backups and local pairing approvals remain independent of movable workspace data. With a custom workspace, the generated session catalog and add-on index live under `RunnerSessions/<profile>/VehicleForge`; the runner receives the corresponding local application-data root.

`studio/workspace_storage.py` stages copies under the destination, checks hashes and package identities, redirects internal project and reference paths and updates cache keys. Activation replaces the selector last. Runner installations are excluded. The startup index records the package store identity so the next launch regenerates stale VFS inputs. Live VFS files stay on the runner. With a custom workspace, Studio captures session output under its Logs directory; native game-side files can still reside with the runner. Cross-volume startup staging verifies a durable workspace backup before swapping directories on the runner volume.

### Vehicle pipeline

GLB/glTF or a previously converted GTA V project → editable project → validation → material and geometry compiler → native compatibility preflight → profile-local installation → startup assembly.

The editor launches a background worker with a job-specific output directory. Commands use a Windows job object and integrated logging. The source exchange format is a ZIP with vehicle.json and relative files under assets/. The importer checks member paths, type, count, duplicate names and total size. It accepts a maximum of 4096 members, 1 GiB uncompressed and 4 MiB of project JSON.

The local reference reader validates the title and stream hashes. It reconstructs a parent-ordered skeleton, wheel anchors and material bindings. Rigid geometry requires 144 bytes of mask per section. The bit for each joint must match the palette on every tier. The Python startup linker validates component links and allocates optional private handling records before launch. The five supported Phoenix handling overrides are mass, brake force, steering lock, suspension raise and engine inertia; Deviant uses its stock coefficients in a private profile. Limits describe measured input ranges. The C++ runtime observes native model validity and vehicle classification.

Read [compatibility.json](../compatibility.json) before pairing builds. Unsupported fingerprints block native launch. Retain the previous local profile and package backup for rollback.

### Resource identities and ownership

Vehicle Forge owns the installed library for each runner profile. A package has a stable model ID, a 64-bit model hash, three named native fragments, model-specific vehicle information and optional private handling metadata. The metadata uses 32-bit JOAAT identities; the startup linker allocates private component links against the pinned stock resource and the other allocated links. Package preflight checks installed identities, required files, hashes and known stock model conflicts. Startup assembly validates the complete selected set, including resource stems and component links. These checks cover the present supported resource types; they are not an exhaustive registry of every stock resource namespace.

Phoenix and experimental Deviant are the current public donor profiles. Each installed model selects its donor independently. Verified donor reference data is reused; compiled geometry, imported materials and owned texture dictionaries remain part of the individual vehicle fragments. The linker retains compatible native dependencies and clones model-specific records as required. Private handling profiles use their own keys and cloned records within a single extended catalog retaining stock entries. Independent native audio authoring and audio isolation remain unverified. This candidate also includes [experimental Schafter3 and Itali RSX profiles](MIXED_DONORS.md) with fixed bodies, restricted occupant layouts and per-model handling. Native validation of this expanded set is pending.

### Startup session and capacity

The linker builds and checks the complete startup resource, streamed fragment declarations and provider manifest before deployment. Three fragment declarations per add-on are appended to the original changeset; vehicle information and optional handling information are included in the startup resource manifest for the verified early integration. The compact environment redirects the private mutable startup archive and reads unchanged original game files directly. The existing approved host, pairing and startup ABI 1 checks remain mandatory.

Installation changes require restaging with the runner stopped and starting a new session. The menu can request registered models on demand and retire tracked entities using native operations. A released streaming request or deleted entity does not establish full model unloading or deregistration.

The startup linker is bounded by the fixed resource allocation, pool and directory extents, and compressed archive entry size. [Issue #25](https://github.com/zexrox/vehicle-forge/issues/25) reported successful offline assembly of 18 add-ons and allocation failure with 67 in an earlier build. Those observations do not establish a universal vehicle limit. Configured libraries measure the proposed set with the startup allocator before copying the incoming package. Updates replace one entry in that measurement. Removal remains available. Staging validates the compressed archive separately and has conditional rollback for provider, archive and profile replacement. An intact previous local package can be restored through Studio. Complete recovery after power loss across all staging resources remains open. Vise Forge's session reader also has a separate [256 accepted-entry limit](https://github.com/zexrox/vise-forge/blob/vise-forge/docs/SESSION_INDEX.md). Increasing menu capacity alone does not increase native startup capacity.


## Default vehicle labels

Studio and the compiler strip a complete manufacturer prefix at the original word boundary. Case folding is only for comparison. An existing year suffix is preserved once. The stable make and name tokens are independent of their displayed UTF-8 values. An earlier version 1 package with a different case-fold boundary is still readable if every stored label and key exactly matches the old rendering of its own identity. Recompile to update that spelling.

Offline review, direct installation and staging check for conflicting add-on text keys. An update replaces the previous identity in the proposed set. Packages without a label version contribute no text. The generated `vehicles.lang` is a default label input. Its byte content does not prove that the native language table consumed these labels. Multiple languages and the ordinary vehicle-entry UI still require separate testing under [#21](https://github.com/zexrox/vehicle-forge/issues/21).

## Wheel joints at rest

Native package preflight checks every tier in the existing vehicle frame. The left wheel is left of the right wheel on each axle, and each front wheel is forward of its rear counterpart. Front carriers descend from the matching `wheel_turn_*` joint. At each corner `wheel_*`, `hub_*` and `caliper_*` share a carrier. The native `brakedisc_*` belongs to the hub. Imported rotor geometry uses the rolling wheel joint. The caliper follows the carrier independently of spin. New packages with donor rims or tyres link four private wheel records with their original dimensions and wheel names. The compiler checks the wheel frames against each donor tier before packaging. The original socket transforms preserve the spindle line. Off-axis pivots, conflicting spin axes and missing or crossed links fail preflight.

The interior `steeringwheel` is separate from the road wheels. Compare both wheel modes and the unchanged donor during forward and reverse travel, both steering locks and suspension compression and rebound over the same obstacle. Repeat from both sides at each visible detail level. Static joint checks cannot certify motion, driver hand contact or steering synchronization.

## Intact collision fit

The import report uses the compiler's placement and the selected, pinned base reference. It compares oriented source bounds with the donor's inherited collision box. Estimated offsets include source wheels and may differ after wheel substitution or reduction. The original drawable supplies a comparison for each face. A positive offset in metres means the collision box extends farther than the visible box.

For a packaged single-set vehicle, native preflight follows the archetype to its composite. Each child must refer to the same shape in both tables. Projecting each child box through its stored transform must reproduce the aggregate. All three tiers must agree on child count and aggregate extent. Studio reports the largest gap for each compiled drawable. These axis-aligned boxes describe reach at rest. They cannot establish exact contact points, clearance against a curb, deformed shapes or passenger access. For [#16](https://github.com/zexrox/vehicle-forge/issues/16), compare at low speed with the unmodified donor on level ground and the same curb and obstacle. Record front and rear false contacts, body penetration, wheel contact and door clearance during entry and exit. Repeat with a second body shape.

## Trust boundaries

![Ownership across components](../assets/branding/architecture.svg)

A project can contain untrusted names, URIs and material data. Only explicitly authorized source assets belong in an exchange. Package indexes, title fingerprints and generated native outputs stay in the local profile. Neither a matching filename nor an installed menu grants title access.

![One session from host checks to retirement](../assets/branding/lifecycle.svg)

Use an isolated host with no active game session when changing a package. Resolve profile and adapter versions before startup. A synchronous callback supplies ordering only within its documented window. It does not prove that native readers have stopped. An acquired provider may outlive lookup, and a stream may outlive its opener. Stop new operations and await native completion before releasing the owning module. If these conditions cannot be established, leave startup unavailable.

The session index is read once by the menu. Registration depends separately on successful native resource processing. Test missing packages, rejected hosts and restart after removal. Capture model validity, distinct entity handles and measured motion separately. An additional spawn does not prove the old handle was destroyed.

### Detail tiers

The shared drawable compiler reduces each primitive through successive grids. Wheels use their own hub space and preserve separate spoke faces. Rigid body surfaces use the original vertex closest to each connected cluster's mean position. Only existing edges can connect corners. Separate islands, split UVs, per-corner attributes and opposite sheets therefore keep their own representatives. A collapsed face may be removed, but a surviving face may not acquire a flipped winding or a collapsed or reversed UV basis. A tiny section falls back to the last surviving tier. Losing an entire moving panel remains a fit error. The high tier, lamp partitions and cabin steering geometry bypass reduction.

Offline comparisons must include primitive coverage, triangle count and vertex count. Preserving seams and small parts can increase memory and draw costs. Compare transition distances, silhouettes, motion, shading, frame times and memory in native gameplay before accepting this change for #33.

### Comparing prepared donors

The Studio import report uses the same measured source wheel centres for every locally prepared profile. It checks all pinned fragment tiers, joint hierarchy and hub consistency, selected panel joints, explicit steering targets and enabled seat guides. It reports measurable front seat pairs and panel joints. The geometry score is the smallest required axis scale divided by the largest, expressed as a percentage. Wheelbase, front track and rear track contribute independently. Close rounded scores are shown as tied when equal. An unprepared profile cannot outrank a measured one.

This comparison describes geometry only. Studio retains the active choice. It does not derive new vehicle classes, scan unqualified stock models, promise hinge alignment or replace native eligibility, handling and gameplay checks. Missing optional profiles appear as informational findings. The selected profile still goes through the normal checks before compilation.
