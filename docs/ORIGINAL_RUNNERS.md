# Using the original runner with installed add-ons

This experimental path runs a byte-identical copy of a supported Windows x64 program. It uses the same package library, compiler, stock catalog and handling data as existing player profiles. Keep working profiles until you have tested your new installation.

| Reviewed Windows x64 executable | Original SHA-256 |
| --- | --- |
| VODKA 0.9.0 | 815b6ab5012f08f1cb6d917ce56204da7303aa794b2c5ef74b22354ab74ecb87 |
| LMB 0.8.1 standard | b5c223483973cadf346830588501bda7d236e008aa8fbc70b55db7ea39efda3d |
| Darner 2026.12.26.01 | 6123c1d22903d987f9325cb4fb4a3a56f3a0195564e56394e9de61c49b67245c |
| Darner 2026.12.25.01 | 8d4682890b4eab29722c6bb5cee10222394f2304fcde1ff04b975e34741ddc95 |

See [release verification and evidence](RUNNER_PROFILES.md#darner-and-runner-updates) for the scope of each check.

## Set up

1. Close the game and start Studio. In **Runner setup**, select the outer Darner folder, the original VODKA 0.9.0 folder or the LARP More Better 0.8.1 folder with its standard `bin/larp.exe`. Leave the install lock and other original files in place. A version label alone is insufficient.
2. Choose **Check and prepare** if prompted. Keep [Vise Forge](GETTING_STARTED.md#choose-a-vise-version) selected and confirm the exact pairing. Studio prepares a private copy without a developer toolchain.
3. Select authorized game files for title 1.0.2.1. Use a hardlink-capable local volume such as NTFS with at least 4.5 GiB free for each private startup archive. Keep exFAT workspaces separate from the game volume.
4. Choose **Compile & Install**. Select **Launch Game**. Check F4 after loading a save. Use the same profile when updating or uninstalling a package. Recompile existing imported wheels to use the new visual bindings. Existing packages and editable projects are never silently rewritten.

To try the other version on the same original installation, choose **Advanced options** and open the separate VISE profile. This choice also appears when required game data is missing. Each new profile requires separate approval. Check the destination before installing packages.

Studio leaves the original launcher and its Play destination unchanged. Starting the original executable directly against original game files does not activate this profile. A previously configured Play link continues to select its own profile. Different profile approvals, add-on lists and saves are kept separate. Choose **Launch Game** or [save a profile-specific Play shortcut](PERSISTENT_PLAY.md) for use with Studio closed. Keep the original program, game drive and chosen workspace connected. Do not copy approval files or put unrelated mods in the private player.

## How startup works

* [Runner inspection](../vehicle_runtime/runners.py) verifies the original host and checks the [pinned runtime inventory](../vehicle_runtime/stock_player.py). The original ABI stays at zero. Trust is scoped to the private path, program, inventory, title and VISE hashes. The support decision never adds an ABI-1 approval or an archive overlay flag.
* The [game view](../vehicle_runtime/game_environment.py) supplies the regular title path to the original runner. The title's parent folder already contains its own private `packs.rpf` before the first read. For this path the [supervisor](../vehicle_runtime/shared_game.py) holds Windows read handles that deny writers before exposing temporary hardlinks, through game exit and link cleanup. The links share file data with the original. Never edit them, change attributes or start the private player outside this workflow. After a power loss or a killed supervisor, surviving links may be writable. Close the game and use Studio to check the original and recover matching entries before retrying. Foreign entries block recovery. The earlier overlay transport remains available to eligible adapted runners.
* [Startup preparation](../vehicle_runtime/reference_host.py) checks installed revisions, the private body and the provider manifest. [Stock VFS preparation](../vehicle_runtime/stock_vfs.py) checks the resource keys, owner set, files and handling digest. It publishes only a complete owned layer while the package lock is held. A changed foreign layer blocks launch. Removing the last package produces an empty layer.
* The ordinary [VISE VFS plugin](https://github.com/letilav0/VISE/blob/v0.9.7/plugins/vise-vfs/README.md) picks up `mods/stream/addon` at pack mount. On 0.9.7, loose common files supply the changeset and the private handling catalog. Whole-archive overrides are disabled. The menu reads the private `addons.tsv`. An index refresh alone cannot add a model to an initialized title.
* [Vise Forge](ARCHITECTURE.md#startup-data) merges a patch into the stock document at launch. Official 0.9.7 uses a complete verified startup document instead. Both paths use the original executable.
* The published [startup callback contract](https://github.com/letilav0/VISE/blob/v0.9.7/docs/vehicle-addons.md#startup-vfs-contract) still governs users of that callback. The ordinary stream route does not call it. Adapter checks remain in force for existing profiles.

## Storage and failure recovery

NTFS measurement on the reference installation found 4,798,213,264 logical bytes and 4,798,214,144 allocated bytes for the private startup archive. It had a separate file identity and one link. Two profiles therefore need roughly 8.94 GiB just for their startup archives. Each can change independently. Do not deduplicate them with hardlinks. Capacity figures in setup apply to this archive. Extra workspace, runtime, pipeline, save and package storage varies with the installation. Keep free space for the incoming revision and rollback. Existing prepared views reuse the archive. If the workspace is on another disk, the game volume also needs a writable location beside the installation.

Preparation checks the source, verifies copied bytes and publishes a complete view. If a folder is unavailable or changed, reconnect it or reselect a verified installation. Do not remove the original, copy permissions between profiles or start another player during recovery.

## Evidence and limits

**Local Vise Forge gameplay.** On the two hashes above, a single-vehicle LMB trial preceded the full fork (`2679806e` with Studio `d68d9222`). The tester confirmed spawning, entering, driving and exiting both C63 wheel variants, Urus, Fortuner, Schafter3 and Itali RSX on both runners. The runs kept all 327 original definitions and added six independent vehicles with 30 streaming resources. All 19 startup changes applied to the original document without a supplied export. These group checks cover the tested builds and vehicles. They do not establish support for arbitrary donors or a public download.

**Final gameplay checks.** The source archive from `3a1a8327` and [Vise Forge 0.9.10-forge.1](RELEASE.md#vise-forge-player-distribution) from `71e2af12` passed the same six-vehicle test on both original runners. Both logs recorded all six spawns and entries, the private handling file, 30 stream registrations and 19 changes applied from the original document. Both sessions ended cleanly. LMB started without an existing `lmb.toml` in the original installation or the new session. The tester reported no issues with the wheels, brakes, steering, suspension, materials or lighting in these runs.

**Fresh Windows setup.** Two clean Windows 11 guests used separate local NTFS game volumes. One imported a Legacy vehicle on VODKA, the other an Enhanced vehicle on LMB. Both installed, updated, removed and reinstalled the package. Studio retained the correct profile and installation after an offline restart without the local download folder. Switching from VODKA to LMB and back reused the verified components and restored the original package list. The local distribution supplied the complete pinned Vise Forge ZIP through the offline folder. Studio verified and installed it automatically. Public acquisition still needs a clean download test after release. Gameplay ran on the physical host.

**Historical official 0.9.10 trial.** With `7655905`, clean Windows 11 installations for VODKA 0.9.0 and LMB 0.8.1 completed first-time preparation without a manual XML export. All seven offline parser cases passed. The six-vehicle case with private handling applied all 19 operations to a readable reference and produced 25 declarations.

**Official 0.9.10 failed native initialization.** Both runners failed when the VFS plugin used the offset read path for a sequential file handle. The corrected fork uses the standard sequential read contract. Studio blocks the old trial profile. Select the original installation again for a new profile.

### Earlier 0.9.7 sessions

On the physical host, the original programs plus six VISE 0.9.7 files reached gameplay with multiple independent vehicles. The first four-vehicle VODKA test and three-vehicle LMB test matched 20 and 15 resource assignments, respectively, against the prepared players. A second LMB run loaded the same four configurations as VODKA with 20 registrations. F4 logged each of the four spawns and entries on both runners. Their compiled catalogs contained all 327 unchanged original records. The user confirmed play and reported wheel defects. A successful spawn is insufficient evidence of correct motion, appearance or lighting. A test that rotated the wheel joints prevented driving despite a successful startup and five logged entries. It was withdrawn. The test profile was restored and all 43 staged files matched the previous driveable set. The second test preserved the wheel quaternions but changed the carrier basis. The user observed unwanted steering and a stationary front tyre. Both variants were withdrawn and their experimental packages fail installation checks. A separate, temporary read-only observer on VODKA measured the opposite roll on the right wheel sockets. During forward motion on the imported control, each right socket showed 75 opposing increments. Each corresponding spacer and hub showed 75 aligned increments. These are angular samples, not a visual acceptance result. The observer was removed before testing the new bindings.

For Imported Wheels, the compiler now binds the right-hand rim, tyre and imported brake disc to the same corner's rolling spacer. A compatible coaxial hub is the fallback where that spacer is absent. It keeps the original wheel pivot for placement and the caliper joint for non-rolling parts. Per-level checks cover rigid owner, deformation record, section mask, common suspension parent and spindle alignment. No change to mechanical joint transforms or handling is required. Older packages without the new binding map keep their existing ownership. Donor Wheels and retained native parts use the game's own component selection.

New packages that retain donor rims or tyres also link the four original mounting records under the add-on identity. The earlier linker kept the body but dropped those records. Once the catalog supplied them, an old socket flip exposed both right brake discs. The compiler now preserves the donor wheel frames on every tier and omits the former automatic brake reduction for a full donor assembly. Existing installed packages keep their original data until recompiled and reinstalled.

The user confirmed the wheel comparison on VODKA 0.9.0 and LARP More Better 0.8.1. Both final sessions registered the same 20 resources for four packages. The logs show entry into both variants of the coupe on both runners and one further imported vehicle on LMB. The manual check covered the right rim faces, brake placement and slow forward and reverse roll. The LMB session reused the isolated test cache and settings through the local test harness. It did not exercise the external launcher button. Structural checks cover both supported donors. Mixed assemblies and other vehicle sources still need individual visual assessment.

The first VODKA attempts redirected the entire archive through VISE. Redirecting even an identical copy of the stock bytes failed during initialization. Pre-positioning the private archive avoided that failure. The runner executable stays unchanged. Testing the exact standard binaries gives no approval for the alternate Zen executable, other versions, arbitrary third-party plugins or future VISE bundles.

The local source checker reports input suitability separately from clean Windows setup, launcher integration and gameplay. A public release still requires review of redistribution rights, explicit approval and a check of the public download. The existing [adapted player tests](RUNNER_PROFILES.md#private-host-evidence) remain separate.
