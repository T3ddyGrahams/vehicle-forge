# Getting started on Windows x64

For play you need a complete [supported original runner](ORIGINAL_RUNNERS.md), authorized game files and enough local space. Keep the original folder and installer lock intact. You can explore the included example without a runner.

[Illustrated Quick Start](QUICK_START.md) · [Studio guide](WORKSPACE.md) · [Build requirements](BUILD.md)

## Installing the Windows alpha

Choose **Download Latest Alpha** in the [README](../README.md). Extract the Windows x64 asset into a new local folder and open **VehicleForge.exe**. Keep the files together. For later versions use **Help → Check for Updates**. See [updates, repair and removal](STUDIO_UPDATES.md). The direct mods route avoids the additional private startup archive wherever supported. The managed route remains available.

## Installing the source preview

Download the **main** source ZIP using GitHub's **Code** button, extract it to a new local folder and double-click [**VehicleForge.exe**](WINDOWS_ENTRY.md). Run it as your normal user. Do not copy files into Windows, change script policy or run Studio as administrator.

After the editor dependencies are ready, Windows Studio shows the [Microsoft runtime terms](MICROSOFT-RUNTIME.txt). Read them before using or redistributing the covered Microsoft portions. **Accept and continue** covers the encoder and the Vise Forge player. **Decline and exit** leaves the existing workspace, game and installations intact. Existing users also see this prompt once. The same choice works across projects and runners, offline and after updates with unchanged terms. See **Help → Microsoft runtime terms**. A separate runner or game-file authorization has its own purpose.

The launcher looks for a compatible local environment or standard Windows x64 CPython 3.12–3.15. Otherwise it verifies and extracts private Python 3.12.10 from python.org. Eight locked packages come from PyPI as needed. It verifies the downloads, imports the libraries in a child process and opens Studio. Neither a Git checkout nor an account is needed.

| Step | Download when missing | Local storage and permissions |
|---|---|---|
| Editor | 107,009,456 bytes of wheels measured for 3.12 plus about 11 MiB for private Python | On the prepared host the Python 3.12 archives and extracted files occupied about 413 MiB, excluding temporary files. Other versions differ. Per-user files. |
| Prepare the original player | Existing VODKA 0.9.0, standard LMB 0.8.1 or supported Darner files. Up to 33.4 MiB from Microsoft if the required Direct3D files are missing. | Separate player and preferences. No source download or Build Tools. |
| Activate the selected player | The Windows alpha includes its matching Vise Forge package. The matching source build downloads 5,005,867 bytes. The separate official VISE 0.9.7 fallback needs 16,076,139 bytes. | Studio checks the seven-component distribution and installs one entry point with the five shared files. See [archive identity and recovery](RELEASE.md#vise-forge-player-distribution). |
| Prepare original resources | User-supplied title 1.0.2.1 and authorization | The direct mods route avoids the extra startup archive. For a profile that needs a private archive, allow another 4.5 GiB on a hardlink-capable game volume. Leave space for packages, temporary files, backups and caches. [Storage options](WORKSPACE.md) |
| Texture encoding | Included in the ZIP | 1,390,592 bytes plus a per-user verified copy. No Rust, C++ tools or Windows SDK required. |
| GTA V conversion | Included with the editor | [Supported inputs](GTA-V.md#local-reader-setup) need no .NET or external reader. |

Choose **Work offline** to open the library, import models, edit projects and save them. To play, choose the [supported installation](RUNNER_PROFILES.md) and original game files. Review the storage plan and confirm the exact pairing. Keep the original folder available.

## Choose a VISE version

Keep **Use Vise Forge (recommended)** selected for new installations. [Darner and newly verified releases](RUNNER_PROFILES.md#darner-and-runner-updates) require this integration. The separate 0.9.7 fallback applies to the original VODKA 0.9.0 and standard LMB 0.8.1 profiles.

- **Vise Forge** — Studio verifies the pinned package and checks its components. Review the proposed mods folder or private player. Select the authorized original game folder. The game reads the startup data directly at launch.
- **Official VISE 0.9.7** — Clear the checkbox only if you want this fallback. Supply readable original startup data or an authorized export.

Review the version and approve the pairing. Existing profiles keep their version.

To change versions, use **Runner setup → Advanced options** to open a separate profile. Approve the new pairing and check the installation destination. You can return to the saved working profile. If a private copy is incomplete, reselect the original folder. Studio checks the cached archive before downloading it again. Keep previous profiles until the new one works.

Use **Launch Game** or the [saved profile shortcut](PERSISTENT_PLAY.md) for add-ons. A launcher that reads the same mods folder may also load those mods. For a private player, the original launcher starts the ordinary installation.

## Runner recognized, add-ons unavailable

- For standard LMB 0.8.1 select the installation root or `%LOCALAPPDATA%\larp-more-better\bin`. Personal presets can stay in place. If setup lists a missing or changed file, restore that file from the matching original release, then choose **Retry setup**. No existing `lmb.toml`, player package or ABI-1 adapter is required. [What Studio checks](RUNNER_PROFILES.md#original-lmb-setup-and-updates)

- For Darner, choose the original launcher folder. If Studio cannot find the game alongside it or through `DARNER_GAME_DIR`, choose the authorized game location. Allow space and time for first-run graphics preparation. F4 may also toggle performance information. Try Insert for the menu.
- After an update, rescan the original folder. **Verify installation** checks the release origin, then **Review update** checks the new pairing. If a check fails, restore the previous original installation at the same path or work offline. Keep the existing Studio profile and its packages. [Compatibility states and recovery](RUNNER_PROFILES.md#recognition-and-compatibility)
- A [Moonshot installation](https://github.com/larp-more-better/larp-more-better/releases/tag/v0.9.1) uses a different runtime. Private player preparation is experimental on this version. Use a separate standard LMB 0.8.1 installation for the previously tested workflow.

- With **0.9.7**, a protected startup file in `common.rpf` requires a separate authorized export. Choose **Select META/XML file…** and select your own authorized `ccs_core_vehicle_nonrpf.meta` or equivalent XML export for build 1.0.2.1. You can also select a provider ZIP or use [GameData/Exports](RESOURCES.md#protected-startup-file). Studio verifies the file and keeps a copy in your workspace. The Studio ZIP does not contain game data. If you have no export, you can still edit offline.
- If **Vise Forge** cannot verify `common.rpf`, check the selected folder and game build. If the verified fork bundle is unavailable, retry after reconnecting or use a saved profile. The failed official 0.9.10 trial cannot start games. Reselect the original folder for a separate installation.
- Standard LMB 0.8.1 can be selected before its first run. You do not need to create `lmb.toml` to prepare the player or launch it. The [LMB gameplay test](ORIGINAL_RUNNERS.md#evidence-and-limits) started without `lmb.toml` in the original installation or the new private session.

A runner version and a successful vehicle compilation do not establish add-on support. Open **Runner setup** and check the selected executable.

- Review the detected installation and the storage estimate. If the selected route needs a private startup archive, use a local hardlink-capable game drive such as NTFS. An exFAT workspace is separate from the game drive. If the game is on exFAT or a shared VM folder, select an authorized local NTFS installation. Changing the workspace alone cannot add this capability.
- **Check local runner files** means the selected installation could not be verified. Expand the details to identify missing or changed files. Select a complete supported installation before setting up VISE. Downloading VISE cannot repair the runner.
- **Activation pending** means Studio recognized an eligible host. Choose **Check and prepare** to review the pairing and verify all six files for the selected integration. The optional diagnostic plugin is unnecessary.
- An HTTP 403 while an older preview tries to build a runner relates to an earlier setup path. The current [original player](ORIGINAL_RUNNERS.md) uses your installed files. If the VISE download fails, use the recovery instructions below.

## Offline recovery

The Windows alpha already contains the matching Vise Forge archive in `Offline` beside **Start Vehicle Forge.cmd**. If it is damaged, extract the same verified Windows ZIP in a fresh folder. Keep the matching runtime from that package. For a source installation, create the folder if needed. Put the original `python-3.12.10-embed-amd64.zip`, the eight matching `.whl` files and, if needed, the matching `VISE-Runner-Bundle-0.9.7-windows-x64.zip` or `Vise-Forge-0.9.10-forge.19-windows-x64.zip` directly inside. Keep filenames intact. Retry setup. Studio verifies the pinned files before use and stores them locally. Missing or incorrect files still need a working connection. See the [build guide](BUILD.md) for the version locks.

The [included encoder](../compiler/prebuilt/NOTICES.md) handles images only. Studio verifies the encoder's source fingerprint, size, SHA-256 and capabilities, then reuses it across extractions. A matching verified previous installation can also be reused. If verification fails, re-extract the original ZIP. Developers can still use **Set up vehicle compiler** with the [local build requirements](BUILD.md).

- With a full cache, start the same command file as usual. On a new offline PC missing inputs require a connection or a verified cache. The setup window offers retry. Interrupted downloads leave previous usable environments available.
- For advanced recovery, use your own original matching Python archive (`python-3.12.10-embed-amd64.zip`) under `%LOCALAPPDATA%\VehicleForge\Studio` and the eight matching wheels in its `wheels` subfolder. See `studio/windows-runtime-py312.lock` or the corresponding lock for the selected Python. The launcher checks their hashes. Never substitute arbitrary executables or loose DLLs.
- If Studio opens, choose **System** → **Check again**. Expand **Show details**. **Missing** and **Check failed** are different. Reconnect removable drives and close programs holding files before using **Retry**. Reopen Studio after repair. If a library still cannot load, check your Windows x64 runtime installation. The included image encoder needs no separate VC++ installation. The existing runner itself may require the [x64 Visual C++ runtime](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist?view=msvc-170) to launch.
- If a VISE download fails, use **Retry download** in **Runner setup**. Only the exact [original archive](RUNNER_PROFILES.md#player-files) can populate that cache. Mixed or changed files require a separate supported folder. Never transfer local approvals between folders or accounts.
- For a failed compiler operation, use **Set up vehicle compiler** again after any required restart. If a tool was blocked by policy, keep editing and consult the administrator. The source build verifies and stages the required Direct3D runtime in the private player folder.

## Recovering an interrupted operation

An archive import creates an editable project together with its converted model. A failed conversion or save can be retried from the same input. If Windows reports a locked package, close the other installer or running session and retry. Keep personal files outside installed package folders. If a replacement stopped between renames, use [the library recovery procedure](WORKSPACE.md#package-status-and-install-review). Only the derived startup compression cache can be rebuilt automatically here. Repair a missing source or runner dependency separately.

## Manual upgrades

Close the game, launcher and Studio. Extract a new ZIP to a new folder. Open its VehicleForge.exe. Review **Settings**, the selected workspace, project library and runner. Compatible per-user inputs are reused. Keep previous files until you have verified your projects and refreshed any [Play links](PERSISTENT_PLAY.md). Do not merge program folders, copy credentials, move your game or overwrite a working runner. Automatic updates are deferred to beta.

## Updating an existing installation

Keep the editable project and its source files. A missing game directory in portable launcher preferences is fine for a private player with a verified Studio game folder. Studio also reads a legacy LMB game-dir.txt hint. When the two installations point to different games, reconnect the correct drive and select the same original game in the launcher and in **Runner setup**. No manual configuration edits are needed.

To apply glass and lighting updates, choose **Update vehicle** in the library or open the editable project and choose **Compile & Install**. The library flags an older glass format when the installed package is linked to that project. **Reinstall** and **Build startup** reuse existing vehicle resources.

Studio checks the GPU joint layout of older packages even if their startup snapshot is current. If Studio reports a **Meshlet joint stride** mismatch, open the editable project and choose **Compile & Install** to replace that package. Rebuilding the startup index alone cannot repair missing glass, indicators or tail lamps caused by the old index format. All detail levels are regenerated together. Packages with matching joint data can stay installed.
