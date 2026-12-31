# Roadmap

## First alpha checkpoint

- Implemented in the candidate · verified update packages, guided repair, diagnostics, folder-based runner discovery, the lightweight catalogue, donor comparisons, surface and audio workflows.
- Awaiting public evidence · empty-cache downloads of the tagged runtime, GitHub-hosted alpha updates and installation feedback.
- Open · [donor qualification](https://github.com/zexrox/vehicle-forge/issues/36), large dictionary limits, moving and breakable glass, mixed lamp states, consistent lower tiers and native behavior across runner updates. Track installation, actual spawning and driving separately.

Vehicle Forge owns Studio, conversion, package preparation and profile checks. New [verified original installations](docs/ORIGINAL_RUNNERS.md) use the Vise Forge fork. Existing profiles retain their approved runtime. [Open issues](https://github.com/zexrox/vehicle-forge/issues) · [Contributing](CONTRIBUTING.md) · [Evidence](docs/progress/report.md)

## Source candidate acceptance

Keep native audio as the default. Measure [optional calculated engine sound](docs/ENGINE_SOUND.md) and isolation separately before claiming gameplay support.

Verify the versioned fork download against the approved local archive before publishing the Studio update. Keep official VISE 0.9.7 with [authorized startup data](docs/RESOURCES.md#protected-startup-file) available. Extend [native coverage](docs/ORIGINAL_RUNNERS.md#evidence-and-limits) separately for each new executable or title build.

## Available today

The **source preview** has a Windows starter and a profile-bound Play shortcut, editor repair, library drop area, automatic Vise Forge preparation for two verified original hosts and a verified image encoder with an optional developer build. Both passed the [six-vehicle test](docs/ORIGINAL_RUNNERS.md#evidence-and-limits) using the local player archive. GLB/glTF editing and previously converted projects remain usable. [Past acceptance](docs/RELEASE.md) and [runtime sessions](docs/PERSISTENT_PLAY.md) apply only to their recorded builds.

[Integration checks](docs/INTEGRATION.md) cover mixed libraries, cache repair and fitted previews. Next, measure native transitions, frame cost and streaming pressure in a controlled driving scene. Check mixed donors, contacts, occupants, lights, deformation and wheel motion before extending gameplay claims.

## P0 — Native vehicle functionality

**First milestone:** A GLB-built independent add-on behaves like a stock GTA VI vehicle in the essential scenarios below. Check the same vehicle in an authorized offline session and retain a stock vehicle as a control. Report fixture coverage, compilation, native entry and observable behavior separately.

| Work | Native acceptance |
| --- | --- |
| [Skeleton, articulation and seating](https://github.com/zexrox/vehicle-forge/issues/13) | Doors, hood and trunk open and close correctly. Normal entry and exit animations use the intended seat and entry markers. Component and bone mappings stay consistent across LODs. |
| [Lamps and emissive states](https://github.com/zexrox/vehicle-forge/issues/14) | Headlights, high beams, tail lamps, brake lamps, indicators, hazards and reverse lights synchronize illumination and emissive materials with the native vehicle state. |
| [Steering, wheel animation and suspension](https://github.com/zexrox/vehicle-forge/issues/15) | The steering wheel and road wheels move correctly, and the suspension compresses and rebounds over a repeatable obstacle. |
| [Material and texture recognition](https://github.com/zexrox/vehicle-forge/issues/11) | Classification and manual overrides remain stable. Paint, glass transparency, reflections and texture bindings render correctly through lighting and LOD changes. |
| [Collision fit](https://github.com/zexrox/vehicle-forge/issues/16) | Import estimates and native package checks compare static envelopes. Verify contact, ground clearance and entry clearance in game. |
| [Additional donor support](https://github.com/zexrox/vehicle-forge/issues/17) | Verify one additional non-Phoenix passenger-car donor while its original vehicle and the Phoenix-based path remain usable. |
| [Spawn, entry and retirement](https://github.com/zexrox/vise-forge/issues/5) | Spawn and drive the add-on, exit, confirm the tracked entity disappears after removal and spawn it again. Occupied and unrelated vehicles remain protected. |

## P0 — General compatibility and stability

- Qualify newer runner revisions and title builds with Vise Forge. Keep shared integration compatible with upstream VISE where possible, and document exact tested combinations and safe rejection of unknown ones. [Host qualification](https://github.com/zexrox/vise-forge/issues/9) · [Studio readiness](https://github.com/zexrox/vehicle-forge/issues/7)
- Detect incompatible models, incomplete components, duplicate model IDs and resource conflicts before build or installation. Improve compilation and staging reliability, streaming, memory use, crash diagnostics and recovery. Preserve original vehicles, original resources and existing packages. [Package preflight](https://github.com/zexrox/vehicle-forge/issues/4) · [Cache recovery](https://github.com/zexrox/vehicle-forge/issues/5) · [Staging rollback](https://github.com/zexrox/vehicle-forge/issues/6)
- Add automated regressions for reproducible builds, updates and failure paths. Exercise stock-provider fallback with Vise Forge. [Build regression](https://github.com/zexrox/vehicle-forge/issues/8) · [VFS fallback](https://github.com/zexrox/vise-forge/issues/6)

## P0 — End-user accessibility

- Validate first-use and repair on clean Windows, the six-file VODKA 0.9.0 profile and fresh LMB activation. Keep development tools out of editing and Play. Use manual upgrades by fresh extraction for the source preview. Automatic Studio updates belong to a future beta.
- Extend [GTA V conversion](https://github.com/zexrox/vehicle-forge/issues/12) coverage to more open layouts and texture formats. The built-in reader has synthetic and local sample coverage. Expand independent native comparisons before claiming broad compatibility.
- Work toward one-click install and removal, a lightweight player mod manager, automatic compatibility checks, and safe updates with backups and rollback. Finished add-ons should eventually be usable without the full SDK, compiler or terminal. [Package status](https://github.com/zexrox/vehicle-forge/issues/3) · [Player-only workflow](https://github.com/zexrox/vehicle-forge/issues/18) · [Vise Forge diagnostics](https://github.com/zexrox/vise-forge/issues/4)

## P1 — Complete vehicle integration

- Verify native damage, deformation and repair after donor data transfer [#24](https://github.com/zexrox/vehicle-forge/issues/24). Transferred records alone do not prove crash behavior. Add independent engine audio, instruments, breakable windows and detachable components.
- Expand handling and physics beyond the verified fields. Improve automatic component mapping, visual skeleton, material, component and collision editing, interior configuration, and LOD generation and optimization.
- The import report compares axle proportions and selected joint availability across prepared profiles with verified reference tiers. Extend the existing donor architecture with [discovery and compatibility assessment](https://github.com/zexrox/vehicle-forge/issues/36). The [two additional fixed profiles](docs/MIXED_DONORS.md) from [PR #29](https://github.com/zexrox/vehicle-forge/pull/29) do not provide general catalog discovery.
- Expand vehicle classes and templates to motorcycles, trucks, buses and specialized vehicles. Explore safe editing and replacement of existing vehicles.
- Improve multiple-add-on management, standardize the versioned package and session-index formats, stabilize SDK and runtime interfaces, and shorten the in-game iteration loop. [Session-index contract](https://github.com/zexrox/vise-forge/issues/7)

## P2 — Extended import and customization

- The [OBJ geometry prototype](https://github.com/zexrox/vehicle-forge/issues/10) converts indexed triangles to an editable GLB. Material libraries remain unsupported. Explore FBX, DAE, Blender integration, dedicated exporters and batch importing separately.
- Explore tuning and upgrade parts, custom liveries and advanced paint, extras and special abilities, specialized components, richer interactive previews, particle effects and advanced drivetrain customization.

## P3 — Long-term modding ecosystem

Explore a community mod browser and distribution platform, plugins and extensions, a scripting API, community vehicle and material libraries, and multilingual support. Research compatibility with a future official PC release and native add-ons beyond vehicles when appropriate inputs and interfaces are available.

Contributors can work on lower-priority issues in parallel. P0 gets the most review and validation attention. Use `research` for unsettled native contracts and keep build results separate from in-game evidence.
