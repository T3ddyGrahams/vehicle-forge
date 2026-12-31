# Studio updates and recovery

## Choose a channel

In **Settings → General** choose Preview for pre-releases and stable releases or Stable for final releases only. Save the setting. The optional startup check is off by default. It reuses the result for six hours and backs off for an hour after a failed automatic request. A manual check makes a fresh request. Public [GitHub release enumeration](https://docs.github.com/en/rest/releases/releases#list-releases) needs no account. A check sends a normal HTTPS request, with no report, account token, project content or local paths.

On the home screen choose **Check for Updates**. Review the version, release notes, size and destination. Save changes when prompted. Choosing **Download & Install** authorizes just the selected update. A channel switch never downgrades Studio.

## What changes

Studio checks the detached RSA signature against its embedded public key, then checks the exact archive length and SHA-256. It checks paths, uncompressed size, architecture, the signed file inventory and the deployed files. The process uses [Windows signature verification](https://learn.microsoft.com/en-us/dotnet/api/system.security.cryptography.rsa.verifydata?view=netframework-4.8.1) with SHA-256. This package signature is separate from Windows publisher signing. Keep Windows security protections enabled.

The running version stays intact. A new folder beside the current one holds the next version. Choose another writable location if necessary. Budget for both versions, the download and any new dependencies. After the new window starts and verifies the required Vise Forge package, the previous Windows entry point forwards to the signed application. Studio keeps the previous folder as a backup. A developer checkout stays independent. From legacy builds without the updater, extract the first Windows package separately and open its executable. Keep the old folder and reconnect your existing workspace. Never merge application trees by copying one over the other.

A failed download or startup leaves the existing version active. On interruption the next starter or update operation checks the pending installation. Unknown files are retained. For manual recovery, launch the prior folder's **VehicleForge.exe** if the new copy is missing or damaged. To open a retained copy independently, use a fresh extraction of its verified ZIP in a new folder. Back up your projects before manual changes.

## Repair and uninstall

Use **Settings → Advanced**. **Repair Vehicle Forge** obtains a verified current or newer copy from the selected channel, preserving local modifications in the old directory. When no matching signed release is online, use your original verified ZIP and a new folder. **Manage components** runs the existing checks for runtime dependencies. Reopen **Runner setup** to review changed integrations. Studio does not transfer authorization to changed components. Existing compatible runtimes stay installed. Incomplete or incompatible pairings use the normal repair flow. Where an approved backup exists, use **Restore backup** in the profile tools.

**Uninstall Vehicle Forge** previews unchanged, signed application files and the optional categories you select. Choose runner integration and installed packages separately for each profile. The native mod transaction checks its receipt. A managed private archive must match the verified profile and original outside its controlled startup data. User files, historical backups, unrelated mods, shaders and saves are retained. An older installation without a trustworthy manifest is preserved. After a locked file warning, close the other application and review the remaining items again. Existing project folders may prevent removal of an empty parent directory.

**Help → Export Diagnostic Report** shows the fields before writing anything. A report contains recognized version and device information, counts and categories of recent events. No telemetry service or automatic upload is involved. Review local detailed logs separately before sharing.

## Maintainer checklist for a later authorized release

1. Review the exact staging inventory. Include the versioned Windows starter from `tools/Build-VersionedStarter.ps1`, the pinned encoder, sources, notices and matching verified Vise Forge archive under `Offline`. Keep private launch commands, local profiles, development assets, keys and credentials outside the package. Check source and binary provenance separately.
2. Set only `VERSION` in [app_release.py](../vehicle_runtime/app_release.py). The versioned starter consumes that value. Keep the pinned source-ZIP starter unchanged. Run `python tools/package_studio.py --refresh-readme` for the intended preview tag and check its exact Windows asset link. Use [SemVer](https://semver.org/) precedence.
3. Use the existing protected signing identity and its matching public key. Back up signing access securely under the same Windows account. Never include the DPAPI file. Initial provisioning with `tools/sign_distribution.ps1 -Initialize` is for a new trust root only. A key rotation needs a separately reviewed transition.
4. Run `python tools/package_studio.py --staged <clean-folder> --output <new-folder> --revision <reviewed-hex-revision> --runtime-manifest <pinned-runtime-json> --key <protected-key>`. This produces a candidate. The explicit `--release` mode is reserved for an approved distribution. Candidate signatures are not sufficient for the public updater.
5. Check every inventory digest and extract in a clean local directory. With separate publication approval, publish the reviewed tag with its Windows ZIP, the matching `.zip.manifest.json` and `.zip.manifest.json.sig` assets, checksums, notices and corresponding source. Check the public URLs before making the README link public.
6. In an isolated older signed test installation, create one project inside and one outside the application. Check the actual Preview list, public download, installation, visible startup, runtime pairing, restart through the previous entry point, original files and project hashes. Verify Stable skips the alpha. Record the exact tag, file digest and result. No test release is necessary.
