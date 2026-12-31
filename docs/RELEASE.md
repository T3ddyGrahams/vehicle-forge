# Vehicle Forge release channels

See [Windows alpha packaging, signatures and update validation](STUDIO_UPDATES.md#maintainer-checklist-for-a-later-authorized-release) for the application package.

## Earlier source Developer Preview

[Quick Start](QUICK_START.md) · [Build inputs](BUILD.md) · [Compatibility](RUNNER_PROFILES.md) · [Play evidence](PERSISTENT_PLAY.md)

## Original Windows runners

On title 1.0.2.1, [original VODKA 0.9.0 and LARP More Better 0.8.1](ORIGINAL_RUNNERS.md) each loaded six add-ons alongside 327 originals. The player applied 19 changes and registered 30 streams per session. Studio uses private profiles, the built-in reader for supported OPEN vehicle files and the included texture encoder. LMB setup was exercised without a pre-existing `lmb.toml`.

Vise Forge reads the startup file directly on these hosts. For the separate official VISE 0.9.7 fallback, provide a [readable authorized original](RESOURCES.md#protected-startup-file) if the startup file is protected. Official VISE 0.9.10 lacks the reader correction. [Synthesized sound](ENGINE_SOUND.md) stays off by default. Historical adapter tests below cover other builds.

### Vise Forge player distribution

The alpha pairs with [Vise-Forge-0.9.10-forge.19-windows-x64.zip](https://github.com/zexrox/vise-forge/releases/download/v0.9.10-forge.19/Vise-Forge-0.9.10-forge.19-windows-x64.zip). Source [`e095cdb15b4b`](https://github.com/zexrox/vise-forge/commit/e095cdb15b4b722cb01e1b9a16bc6605bcbdaf64) integrates VISE v0.9.10. The archive is 5,005,867 bytes. SHA-256 `1aaffabb8506d8ac8dfda07679a91ff20fd149f358d4b8d99f424e8a1cf94d53`.

The [runtime policy](../vehicle_runtime/player.py) pins the version, upstream revision, source commit, size, archive digest and component identities. The archive contains the proxy and mods entry points, core, menu, VFS and two profiles. Use a single entry point per installation. Preserve the manifest, notices and corresponding source. A source build can download the archive directly. The Windows ZIP includes those same bytes under Offline.

Use a new archive version for changed bytes. Compare the public download with the approved pins before updating the companion application. Keep previous working profiles and separate trust decisions. See [offline recovery](GETTING_STARTED.md#offline-recovery).

### Local installation evidence

Historical forge.1 results follow.

The [native and Windows checks](ORIGINAL_RUNNERS.md#evidence-and-limits) used the source ZIP at `3a1a832708a079efb3e39f42da6eaac49d83b48c` (SHA-256 `e3796758f97abdbe861a57ffd22abb7c0e50ff58b2e781e4b881b56962d5f4dc`) before the notice and archive-pin update. The distribution test used the complete fork ZIP from a local folder. The local tests establish component behavior. Public acquisition is checked separately.

With an empty cache, allow about 132 MiB for that source archive, Vise Forge, the embedded Python 3.12 runtime and eight editor libraries together. A missing Direct3D package adds about 33.4 MiB. The runner, game files and vehicle imports are separate. [Private archive space](ORIGINAL_RUNNERS.md#storage-and-failure-recovery) is needed on the game volume even when the workspace is on another disk.

## Source distribution review

The GitHub source ZIP has two [approved binary exceptions](DISTRIBUTION.md), the [Windows starter](WINDOWS_ENTRY.md) and [project image encoder](../compiler/prebuilt/NOTICES.md). Approval covers only the listed hashes. Preserve the dependency notices and equal access to the matching sources and build scripts. Verify the archive using `python tools/check_bundle.py vehicle-forge-main.zip`. Review all outgoing commits, pending files and the extracted ZIP with its top-level directory. Exclude native inputs, private paths, caches, approvals, credentials, downloaded dependencies, all other compiled files and helper outputs from history, LFS, CI uploads and remote storage. Keep required notices, source pins, lockfiles, scripts and licensed examples. [Third-party review](../THIRD_PARTY_NOTICES.md).

## Historical developer review 0.1.0-dev.1

The following records refer to earlier branches and installations. Use the current guides above for setup.

| Runner | Historical private gameplay | Developer Preview status | Current source build evidence |
| --- | --- | --- | --- |
| LARP City | PASS | Experimental | Current pairing not tested in gameplay |
| Vodka 0.7.2 | PASS | Validated reference | The integrated SixNG reader prepared the original startup XML from local GameData. Forge Kestrel compiled, installed and registered. The maintainer confirmed successful spawning and driving. All 327 stock models were valid alongside Kestrel. |
| Vodka 0.7.7 development | Not tested | Experimental | Patch applicability checked on commit `6a4f304` |

The historical console reference profile identifies LARP City. Existing profile keys and user labels stay valid. A family name alone does not grant startup capabilities. Check the exact host fingerprint, adapter ABI 1, title build 1.0.2.1 and component fingerprints. The recognized stock Vodka executable lacks synchronous notification. Its adapter-enabled variant is part of the same family.

## Kiri ’86 reference vehicle

The new bundled example was imported through Studio, compiled and installed on the isolated VODKA 0.8.1 ABI-1 setup using authorized title 1.0.2.1 resources. Both the original import and configured project compiled successfully. The native startup mounted the five example resources and a separate handling catalog entry. All 331 model hashes (327 stock and four add-ons) were valid before and after the controlled follow-up drive. Spawn, entry, driving, stationary exit, re-entry and environmental headlight projection were observed. One earlier mixed-vehicle session ended with an access violation at `0x2215c35` after driving and an exit input. The controlled follow-up did not reproduce it; its cause is unconfirmed and may be runner-related. Collision stability, wheel animation, multiple concurrent instances, complete native light states and LOD transitions remain unverified. See [the example evaluation](../examples/kiri86/README.md).

## Historical local preparation

The earlier integrated-reader trial used a locally built helper, external headers and a separate runner setup. For the current preview follow [resource preparation](RESOURCES.md) and [original runner setup](ORIGINAL_RUNNERS.md). Keep existing authorized XML and indexed exports for the default profile.

## Contributor checks

Use a fresh checkout and an empty local configuration. Record the commit, tool versions, passed and skipped tests and the exact offline or native scope. Test missing inputs and an incompatible executable before reporting startup support. Keep generated caches, full logs with local paths, private packages and game inputs out of contributions.

This Developer Preview is source only. The initial reference target is Vodka 0.7.2 with startup ABI 1 on title build 1.0.2.1. Vodka 0.7.7 and LARP City remain experimental and are outside the initial gameplay acceptance scope.

The integrated reader acceptance used Vehicle Forge `f9f1fdb`. It reproduced the original 1,590-byte XML from the protected stock archive with an empty resource cache and without a separate SixNG installation or manual XML export. The native registry accepted all 328 identities. The maintainer confirmed that Kestrel spawned and was fully drivable in this setup. The earlier fresh-pair test verified restart persistence and Kestrel's private handling key `285556f0`, including a serialized engine-inertia value of 0.30 alongside Phoenix's unchanged 0.165. Live numeric handling readback and comparative driving measurements were outside the final acceptance.

## Independent public-source acceptance

On 17 December 2026, fresh clones of the public default branches were used to build Vehicle Forge (`c0bd59c8320c6d9bf5e4a1e9ffb8a2f7782c1317`), Vise Forge (`ea910d9f232b958f7583a5838d5f65d89fa5f384`) and Vodka 0.7.2 (upstream `eeb86aeed707beb080e1be68b2aec411ac8d9cbd` with the published ABI-1 patch). The fresh binaries used the documented local evaluation procedure and retained fingerprint checks.

- **Resource preparation and installation.** Studio's **Scan and prepare** generated the component catalog input and verified the original 1,590-byte startup XML from authorized title build 1.0.2.1 GameData with an empty resource cache. **Compile and install** built the public Kestrel example and installed it in the new runner profile. No prior Forge binaries, resource exports, caches, runner installation or add-on packages were reused.
- **Native registration and entry.** All **328** unique model hashes passed both native model-validity and vehicle-type queries. This included all **327** stock vehicles and Forge Kestrel (`0xb9b296cd940e3afe`). Vise Forge logged `Spawned & entered Forge Kestrel`, and the maintainer confirmed driving it.
- **Independent handling.** The generated startup catalog contained a separate Kestrel handling record (`0x285556f0`) with `fEngineInertia = 0.30`. The Phoenix record retained `0.165`. This was a serialized catalog check. Live numeric handling readback and comparative driving measurements were outside this test.

The test used a separate game copy and fresh local settings under the existing Windows account. It did not use an OS-isolated account. The maintainer supplied a local save to reach the playable world and performed the driving test manually. Restart persistence after gameplay, other runner versions and other add-on models were outside this run.

### Earlier Studio 27 validation

Studio 27 used the same five compiler mappings and bounds. Private Vodka comparisons measured changes to mass, brake force, steering lock, suspension raise and engine inertia on independent profiles. Earlier private runner sessions also verified driving and re-entry. Those results are separate from the public Kestrel run above. The supported compiler still uses the Phoenix donor on build 1.0.2.1, and the menu can only confirm deletion when the tracked, unoccupied entity is owned by the active script and the native existence check clears.

## Installation, verification and recovery

Use [Getting started](GETTING_STARTED.md) for manual upgrades and [Play recovery](PERSISTENT_PLAY.md#recovery) for missing packages or moved installations.
