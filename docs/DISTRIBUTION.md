# Source ZIP and binary inventory

## Windows alpha and source archives

The Windows asset uses a versioned starter built from [the Windows entry point](../tools/studio_entry.c), the texture encoder, the sound library built from [engine_sound](../engine_sound), and the [pinned Vise Forge runtime](https://github.com/zexrox/vise-forge/releases/tag/v0.9.10-forge.19). Retain the accompanying notices, Microsoft terms and corresponding source. Use the same version tag in [the source repository](https://github.com/zexrox/vehicle-forge) for the full build scripts. The [packager](../tools/package_studio.py) signs a file inventory and the separate update manifest. Keep signing credentials outside the tree. Windows Authenticode is separate.

## Source repository exceptions

Vehicle Forge project code is Copyright © 2026 zexrox and contributors, distributed
under [GPL-3.0-only](../LICENSE), without warranty. Keep the whole source tree,
including scripts, license texts, notices, build inputs and version pins.
The two project executables below are unsigned Windows x64 builds. Neither the
compiler toolchains nor the build steps are required to use these files.

The maintainer approved exactly the two SHA-256 values below as exceptions to
the source repository's binary exclusion policy. This decision covers these
builds only. Keep the corresponding sources, build instructions, integrity
checks and notices available with them. A replacement needs separate review.
The Vise Forge player is distributed separately under its own terms.

| File | Purpose | Bytes | SHA-256 |
| --- | --- | ---: | --- |
| [VehicleForge.exe](../VehicleForge.exe) | Starts the adjacent [command file](../Start%20Vehicle%20Forge.cmd) | 27,136 | `e27e25845309c1674931a5889692db3ab847cb427c46624728d47bf4c24a210c` |
| [vehicle-texture-encoder.exe](../compiler/prebuilt/windows-x64/vehicle-texture-encoder.exe) | Encodes images during vehicle compilation | 1,390,592 | `f9fcaa13195e50a9e0722256927f7535608a5e0baabd805f38f9966b157a2450` |

## Source access for this revision

The source ZIP and Git tree that contain these two files also contain
the project code, scripts, build definitions, notices and pinned inputs
for both. Download the entire tree at the revision of the executable.
In a Git checkout use that commit, including for a historical download.
For a GitHub download, keep the archive and record the commit before
switching versions. The current branch can change.

The Windows starter was added on 2026-12-26 in `0451d1c`. The encoder
was separated from the resource tools on 2026-12-23 in `921b3de`.
Their build inputs have not changed since those respective revisions.
See the [source directions beside the encoder](../compiler/prebuilt/windows-x64/README.md)
and [project license history](../THIRD_PARTY_NOTICES.md).

## Matching sources and notices

* **Starter** — [C source](../tools/studio_entry.c), [resource definition](../tools/studio_entry.rc),
  [icon](../assets/branding/app.ico) and [build recipe](../tools/Build-Starter.ps1).
  The four SHA-256 values in `STARTER_INPUTS` in the [archive checker](../tools/check_bundle.py)
  identify the exact inputs even outside a Git checkout. See the [starter instructions](WINDOWS_ENTRY.md).
* **Encoder** — [Rust package](../compiler/texture_dictionary/), [build recipe](../tools/build_texture_encoder.py)
  and [fingerprint definition](../tools/encoder_release.py). The reviewed source fingerprint is
  `322847238032ac3d30b43efeeb95f792c3e79398ce99a6e424d8d3be02635945`.
  Preserve LF on source inputs. [Cargo.lock](../compiler/texture_dictionary/Cargo.lock)
  identifies the sources and exact checksums or Git revision. The
  [versioned download index and build instructions](../compiler/prebuilt/NOTICES.md)
  cover 59 registry packages and two Git packages on this target, including build dependencies.
  The additional `libc` lock entry is for other targets.
* Keep the [package license texts](../compiler/prebuilt/LICENSES.txt),
  [supplementary notices](ENCODER-NOTICES.txt), [OpenRage MIT notice](../compiler/OpenRage-LICENSE.txt),
  [Rust library notices](../compiler/prebuilt/RUST-LIBRARY.txt) and
  [project and asset credits](../THIRD_PARTY_NOTICES.md) together.
  Retain MIT notices, BSD notices, conditions and disclaimers, Unicode terms
  for `unicode-ident`, Zlib terms for `zlib-rs` and Apache 2.0 terms for `zopfli`.
  Preserve applicable upstream notices and identify any changes when redistributing
  modified sources. The JPEG dependency credits the Independent JPEG Group.
* OpenRage [source and additional notices](https://github.com/ragetools/openrage/blob/5f5c0d5dd4e38c6938434a289377b9694ededafc/LICENSE-third-party.md)
  are revision-specific. Preserve the manifest's disabled default features.
  The two locked Git components are [or-io](https://github.com/ragetools/openrage/tree/5f5c0d5dd4e38c6938434a289377b9694ededafc/crates/io/or-io)
  and [or-io-macros](https://github.com/ragetools/openrage/tree/5f5c0d5dd4e38c6938434a289377b9694ededafc/crates/io/or-io-macros).
  Cargo uses the repository root at that revision for workspace settings.
  Review a source mirror separately before redistribution. A general dependency
  checkout can contain files outside the selected features.
* Rust 1.100.0 [library sources](https://github.com/rust-lang/rust/tree/0ef1bc386059596dada8fb65b50425aab2ea637a/library)
  are also available as [rust-src](https://static.rust-lang.org/dist/2026-11-12/rust-src-1.100.0.tar.xz)
  (SHA-256 `107afa7819b500c573b21a160b08f1a20bc2dfd99550717e1ffbbdb09da7ec6e`).
  See also [full Rust sources](https://static.rust-lang.org/dist/2026-11-12/rustc-1.100.0-src.tar.xz)
  and [upstream checksum](https://static.rust-lang.org/dist/2026-11-12/rustc-1.100.0-src.tar.xz.sha256).

## Maintainer verification

Use a fresh extraction and an x64 Visual Studio developer PowerShell with
MSVC 14.51.36231, Windows SDK 10.0.26100.0, Python 3.12+, Rust 1.100.0
(`0ef1bc386059596dada8fb65b50425aab2ea637a`) and Cargo 1.100.0 (`3acc79c0c`).
Run from the root of the source tree. Use an empty target directory and
compare both hashes above. Different tools may produce different bytes.

```powershell
$work = Join-Path $env:TEMP ([guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path $work | Out-Null
./tools/Build-Starter.ps1 -Destination "$work/starter"
cargo fetch --locked --manifest-path compiler/texture_dictionary/Cargo.toml --target x86_64-pc-windows-msvc
if ($LASTEXITCODE) { throw 'Dependency fetch failed' }
$oldOffline = $env:CARGO_NET_OFFLINE
try {
    $env:CARGO_NET_OFFLINE = 'true'
    python tools/build_texture_encoder.py "$work/encoder"
    if ($LASTEXITCODE) { throw 'Encoder build failed' }
} finally {
    $env:CARGO_NET_OFFLINE = $oldOffline
}
$starter = "$work/starter/VehicleForge.exe"
$encoder = "$work/encoder/x86_64-pc-windows-msvc/release/vehicle-texture-encoder.exe"
Get-FileHash -Algorithm SHA256 -LiteralPath $starter, $encoder
dumpbin /dependents $starter
dumpbin /dependents $encoder
```

Check the complete GitHub-format archive with
`python tools/check_bundle.py PATH_TO_SOURCE_ZIP`. Inspect the new notice files
and their links separately. Self-checks cannot establish the authenticity of
an untrusted download.

## Redistribution checks

### Shared Microsoft runtime terms

The [complete agreement](MICROSOFT-RUNTIME.txt) covers Microsoft's proprietary
runtime code in the Windows texture encoder and the four named Vise Forge
modules. VehicleForge.exe uses Windows system DLLs without a linked CRT.
The separate player ZIP carries its own notices, including licenses/Runtime.txt.
The same agreement appears in the Vise Forge release notes.

Before using or redistributing those Microsoft portions you must agree to
the runtime terms. For normal use, start Studio from the source ZIP. Once
the Python interface is available, **Accept and continue** covers both
packages, before Studio probes the encoder or acquires the player.
Downloading a ZIP, keeping a previous installation or approving a runner
does not indicate acceptance. Studio stores only the terms version, SHA-256
of the terms with normalized spacing, acceptance state and UTC timestamp
in the current user's local preferences. Studio never sends this record.
Missing or invalid records and changed terms require a new choice.

Distributors must agree themselves and require their distributors and
external end users to agree to equally protective terms for those Microsoft
portions. Preserve the terms, notices and corresponding source access.
These obligations leave the GPL and MIT rights to the project code intact.
No agreement is needed to read the project source or exercise those rights.

### Build and distribution references

* Keep [GPLv3](../LICENSE) sections 1, 4–6, 10 and 12 in view. For online delivery
  under section 6(d), make the matching Corresponding Source available with
  equivalent access at no extra charge. Tell recipients where to find it next
  to the object code. Include modification notices, dates, source files, scripts
  and applicable third-party sources. Maintain access even when relying on
  another server. Preserve the precise version, independent of a moving branch.
  Keep a readable copy of the exact source and its dependencies, including
  the build scripts, while distributing an executable. Maintain these links
  beside each binary and restore equivalent free access if a host disappears.
  Preserve the notices when mirroring. Avoid redistributing unrelated files
  from dependency trees. No paid download, account or source request is needed
  for the listed public dependency sources.
* The starter links without the CRT and imports Windows system DLLs. The
  encoder uses [static CRT linkage](https://doc.rust-lang.org/reference/linkage.html#static-and-dynamic-c-runtimes).
  Its linked release libraries are `libucrt.lib`, `libcmt.lib` and
  `libvcruntime.lib`. See [Microsoft's CRT classification](https://learn.microsoft.com/en-us/cpp/c-runtime-library/crt-library-features?view=msvc-170).
  These components remain subject to their own terms.
* The [SDK list](https://learn.microsoft.com/en-us/legal/windows-sdk/redist)
  covers the unmodified x64 UCRT library as linked into an application, subject
  to the [SDK terms](https://learn.microsoft.com/en-us/legal/windows-sdk/license).
  Verify the applicable licensed edition, user and distributor conditions,
  attribution and restrictions. For [VS Community 2026](https://visualstudio.microsoft.com/license-terms/vs2026-ga-community/),
  the [redistributable list](https://learn.microsoft.com/en-us/visualstudio/releases/2026/redistribution)
  does not explicitly identify the two static VC archives in the tools library
  directory. The [deployment guide](https://learn.microsoft.com/en-us/cpp/windows/choosing-a-deployment-method)
  describes static linking. Verify coverage of the specific linked output
  with the applicable license. Retain the Windows SDK requirements for
  linked results, notices, downstream protection and Windows-only use of
  Microsoft components. No separate .lib or debug runtime is provided.
  Microsoft runtime portions are copyright Microsoft Corporation.
* GPLv3 sections 1 and 6 exclude qualifying System Libraries from
  Corresponding Source. The unmodified Microsoft runtime portions are
  supplied with the normal compiler and platform development tools to
  support the Windows ABI and standard interfaces. The project relies on
  that limited exception for qualifying portions only. It confers no
  Microsoft redistribution rights. Keep project and dependency source
  available and free of additional restrictions. If the applicable terms
  cannot be met together, withhold the affected binary under section 12. No legal clearance is asserted.
* CPython, Python packages, official VISE, Windows dependencies and optional
  developer tools are obtained separately. Their terms apply independently.
  Keep game files, runners, private projects, caches, approvals, debugging
  symbols and build directories out of the source ZIP.
