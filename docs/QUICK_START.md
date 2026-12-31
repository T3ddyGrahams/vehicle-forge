# Vehicle Forge Quick Start Guide

**Using an original runner?** Studio can prepare [VODKA 0.9.0, standard LMB 0.8.1 or Darner](RUNNER_PROFILES.md) without a development environment.

**Windows x64 Alpha.** [Home](../README.md) · [Requirements and recovery](GETTING_STARTED.md) · [Studio reference](WORKSPACE.md) · [Compatibility](RUNNER_PROFILES.md)

To preview paint, lamp groups and wet roads, use the [material and lighting guide](MATERIAL_PREVIEW.md). [Repair a recognized runner](GETTING_STARTED.md#runner-recognized-add-ons-unavailable) if installation is unavailable.

## 1. Start Studio

Use [Download Latest Alpha](../README.md) to get the Windows x64 ZIP. Choose **Extract All** in a new folder, then open **VehicleForge.exe**. See [updates and repair](STUDIO_UPDATES.md).

Keep the setup window open. [Offline recovery](GETTING_STARTED.md#offline-recovery) accepts verified original downloads. It checks for compatible Python and editor libraries and downloads missing inputs. On a PC without cached files, allow about 113 MiB of downloads for the Python 3.12 route plus space for extraction. Studio opens automatically. Choose **Work offline** to try it without a game.

At the welcome window, review the [Microsoft runtime terms](MICROSOFT-RUNTIME.txt) for the texture encoder and Vise Forge. **Accept and continue** saves your agreement locally for both. **Decline and exit** closes Studio without touching your projects or installations. Open the terms again from **Help → Microsoft runtime terms**.

![Studio home with the example vehicle and update controls](screens/alpha-library.png)

*The empty library offers **Open example**. Your saved vehicles will appear here later.*

## 2. Choose storage

Keep the default workspace or choose a writable location in **Settings**. Keep the editor folder separate from projects, games and runners. Reconnect removable drives before opening existing projects. See [workspace location](WORKSPACE.md#workspace-location) for file system constraints.

Open **System** in the library if setup needs attention. **Check again** refreshes the counts. **Show details** explains failures. **Install all missing requirements** considers the core editor and explicitly selected features only. A failed check can also mean a file is locked.


Open **System** to check current dependencies. The optional source compiler is separate from editing.

## 3. Configure the runner

Close the game. In **Runner setup**, choose **Select runner folder…** and select the installation your launcher uses. For LARP More Better, the installation folder or its `bin` folder works. For Darner, choose the outer folder. Leave installer locks in place. The normal workflow needs neither a runner ZIP nor a typed checksum.

Review the detected runner and destination. Studio prefers **Mods folder** on supported installations with a streaming runtime. If the publisher is unconfirmed, choose **Trust & Install** only for an installation you trust. Studio remembers that local decision for the exact pairing. A mismatch blocks setup. Existing profiles keep their selected integration. See [runner checks and setup choices](RUNNER_PROFILES.md#connect-an-existing-installation) and [the separate 0.9.7 option](GETTING_STARTED.md#choose-a-vise-version).


*Studio remembers the selected installation. Use **Change runner folder** to switch.*

Studio verifies the bundled runtime or its approved local cache. If this build needs a runtime download, the setup shows its size. This is separate from checking the runner. Keep existing plugins and backups intact.

## 4. Select original game files

If asked, choose **Select original game files…** and select your supported game directory.

- **0.9.7** — Choose **Use clear files only** for readable inputs. For a protected startup file, choose **Select existing META/XML file…** or **Select META/XML file…** and select your authorized `ccs_core_vehicle_nonrpf.meta`, matching XML export or provider ZIP. You can also use the [workspace export folder](RESOURCES.md#protected-startup-file). A separately configured reader has its own permission prompt.
- **Vise Forge** — Studio verifies `common.rpf` for build 1.0.2.1. The game reads the startup document at launch. No separate export is required.

## 5. Prepare and finish

Studio checks and caches the [included Windows x64 texture encoder](../compiler/prebuilt/NOTICES.md) automatically. Keep the ZIP contents together. If integrity checks fail, extract a fresh copy. A developer can also choose **Set up vehicle compiler** to build locally.

Use the included image encoder for supported setups. Advanced source builds are covered in [Build](BUILD.md).


*Only the optional source build requires development tools. Review the download size and approval prompts before continuing.*

Review any destination or environment replacement prompt and finish runner setup. A verified runner alone does not mean original game files have been prepared.

## 6. Import and edit a vehicle

**GLB or glTF** — Use **Import vehicle** or drop the file on the dashed sidebar target. Keep a glTF file with its buffers and textures. A single supported model should open directly. For the included example, choose **Open example**. Start in **Overview** and review the fit in **Donor Vehicle**. Use **Materials** and **Wheels & Suspension** to check the import. Keep the suggested ID if it is available. Save the editable project outside the extracted source.

To change settings while editing, click the gear in the top toolbar or press **Ctrl+,**. The project stays open. Use **F1** for help, **F11** to enlarge the viewport and **Ctrl+J** for the full operation log. The [workspace guide](WORKSPACE.md#edit-a-vehicle) explains where to find each editor.

![Kiri ’86 in the editor with the Overview fields and Compile & Install at the top](screens/editor.png)

*Some images show an earlier layout. The Source preview shows the model you opened. Check the wheel source and native output separately.*

**GTA V** — Drop a supported OPEN archive or folder into Studio or select **Import GTA V Vehicle**. The built-in reader works offline for supported Legacy and Enhanced files. Keep companion textures and metadata together. Extract a RAR first if Windows cannot read it.


*Check **System** if a source file is missing. [Reader and conversion details](GTA-V.md)*

**OBJ geometry prototype** — Choose **Import vehicle** or drop a UTF-8 `.obj` with triangulated faces. Supply position, UV and normal indices for every corner. The importer keeps object and group names, splits UV seams, converts the vertical UV convention and creates an editable GLB beside the new project. It leaves the original file alone. Review scale, axes, wheel anchors and the unassigned material before compiling.

Files are limited to 64 MiB, one million triangles and one million entries per attribute. OBJ material libraries, material assignments, vertex colours, curves and untriangulated polygons are outside the prototype. Studio stops on unsupported input and reports the line. Use GLB with embedded textures when the source needs materials or a hierarchy.

**Check the fit.** Start in **Source**. Choose **High**, **Medium** and **Distant** below the viewport. Compare small trim, both wheel arches and the position of each hub. Fitted views show selected source parts. A donor part appears in the game. If the fit cannot be prepared, Studio returns to Source. Check **Runner setup**, the selected donor and the wheel anchors before retrying.

## 7. Compile and install

Use **Compile & Install** in the editor with a prepared profile. Check the destination and resolve any identity conflict. On success, check **Installed vehicles** for one entry. Use **Launch Game**, load a save, press **F4** and open the vehicle spawner. Select your installed display name and the spawn or enter action. After updating or removing a package, start a fresh session. The [compatibility record](RUNNER_PROFILES.md) explains what has actually been observed.

## 8. Updates and troubleshooting

Close Studio, the game and any linked launcher. Extract the newer ZIP into a **fresh** folder. Start the new copy using step 1. Check your workspace and saved runner. Keep the old source until any linked Play target has been refreshed and verified. Do not copy approval files. If tools need rebuilding, follow step 5. If the connection drops, retry setup when online or use [offline recovery](GETTING_STARTED.md#offline-recovery).

If a package folder contains extra files, move your own files to a safe location before retrying the update or removal. After an interrupted replacement, use **Build → Restore previous vehicle** in the affected profile. A damaged startup compression entry is regenerated on demand. Leave the game’s shader and pipeline caches in place.

Images use the licensed Kiri example. See [editor views and common fixes](ALPHA_GUIDE.md).

## Play with Studio closed

For a **Mods folder** installation, a direct start requires a compatible, enabled loader and matching game directory. Test through Studio first. If the ordinary launcher does not load the same integration, keep using Studio. For a **Separate player**, choose **Save Play shortcut…** in **Runner setup** and use the named shortcut for that installation. Keep the extracted Studio folder. See [Play and recovery](PERSISTENT_PLAY.md) for removal, settings and older launcher profiles.
