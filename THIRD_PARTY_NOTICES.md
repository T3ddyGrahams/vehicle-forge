# Third-party review

**Microsoft runtime code** · Copyright (c) Microsoft Corporation. All rights reserved. The [supplementary runtime terms](docs/MICROSOFT-RUNTIME.txt) apply to the proprietary Microsoft portions of the Windows texture encoder and four Vise Forge modules. Users and distributors must agree before using or passing on those portions. Keep these terms and all notices with the builds. See [distribution details](docs/DISTRIBUTION.md#shared-microsoft-runtime-terms).

Vehicle Forge's original code is Copyright © 2026 zexrox and licensed under
GPL-3.0-only. The [original MIT text](docs/LEGACY-MIT.txt) is retained for earlier
revisions through `870e2bc`. Project code changed to GPL-3.0-only on
2026-12-17 in `afc2e42`. Third-party terms stay with their contributions.
Vise Forge is independently MIT-licensed.
The runner patches retain their GPL-3.0-or-later terms and accompanying license.

Vehicle Forge adapts the SixNG contributors' GPL-3.0-only
`crates/sixng-core/src/{gamecipher,gameexe,rpf9toc}.rs` at revision
`7010e8840e202ca7aef1c199a819ac41ac6d9cef`. Vehicle Forge adapted the reader on 2026-12-17 and revised resource
access on 2026-12-20. The adapted code in
`compiler/texture_dictionary/src/` uses the locally supplied, fingerprinted
title executable and archive to read the single stock startup XML row.
`compiler/sixng_clear_changeset.py` retains the separate clear-entry path.
SixNG binaries, title executables, game data and key material are external.
The root LICENSE includes the GNU GPL version 3 text. See the
[SixNG source and license](https://github.com/holdmysocks/SixNG/tree/7010e8840e202ca7aef1c199a819ac41ac6d9cef).

The optional offline passenger pose preparation uses a separately source-built
[SixNG CLI at revision cee1b17](https://github.com/holdmysocks/SixNG/tree/cee1b17a89024c4874d4928d74c968c008bb197d) (GPL-3.0-only) to evaluate authorized local native animation clips. Its executable and generated pose data are kept outside the repository.

For source-only use, the locked Python dependencies are installed separately.
PySide6 Essentials and Shiboken6 6.12.1 offer a GPL-3.0-only option alongside
their other license options. The locked NumPy, Pillow, PyOpenGL, mmh3,
zstandard and zopfli dependencies report permissive terms in their distribution
metadata. Preserve upstream copyright and license notices in the separate local installations.

The adapted meshlet encoder retains the [OpenRage MIT notice](compiler/OpenRage-LICENSE.txt). Rust pins or-io through compiler/texture_dictionary/Cargo.toml and Cargo.lock. The two included project binaries are the Windows x64 image encoder and the [Windows starter](docs/WINDOWS_ENTRY.md). See [source links and build instructions](compiler/prebuilt/NOTICES.md) and [dependency notices](compiler/prebuilt/LICENSES.txt). All other build outputs remain excluded.

Studio references [CPython](https://www.python.org/), PyPI and official Rust and Microsoft installers. Their own notices and terms apply. Supported originals use the separately distributed [Vise Forge fork](https://github.com/zexrox/vise-forge), based on [VISE 0.9.10](https://github.com/letilav0/VISE/releases/tag/v0.9.10). Official [VISE 0.9.7](https://github.com/letilav0/VISE/releases/tag/v0.9.7) remains a fallback. Retain all bundled notices and review [distribution inputs](docs/RELEASE.md) before redistribution. Neither player archive is part of this source tree.

The [built-in vehicle reader](docs/GTA-V.md) is project source. Its format references include the [OpenRage PC records](https://github.com/ragetools/openrage/tree/5f5c0d5dd4e38c6938434a289377b9694ededafc/crates/io/or-io/src/gta5) under the [MIT notice](compiler/OpenRage-LICENSE.txt). It reads unencrypted resources. It uses no CodeWalker assembly, game keys or external reader. The inactive historical .NET project under tools/gta5 contains dependency references to CodeWalker.Core and SharpDX. Their payloads are excluded. The [reviewed terms](https://raw.githubusercontent.com/dexyfex/CodeWalker/485d56bec00262ed7fa472261cce7bbc6202b96e/Readme_Src.txt) do not establish permission for general-purpose integration. Studio never acquires, builds or runs that project.

The [distribution inventory](docs/DISTRIBUTION.md) identifies both executable
builds, matching sources and redistribution checks. Retain the
[supplementary notices](docs/ENCODER-NOTICES.txt) with the package license
texts. This software is based in part on the work of the Independent JPEG Group.

## Kiri ’86 reference vehicle

`examples/kiri86/kiri86.glb` is the original model and its embedded textures by Daniel Zhabotinsky, [Kiri ’86 – Low poly model](https://sketchfab.com/3d-models/kiri-86-low-poly-model-5c17c582ef9549798f694b660feea42a), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). This asset retains its own license alongside the GPL-3.0-only SDK. The GLB is unchanged; the accompanying Studio project contains Vehicle Forge configuration. Native conversion modifies the representation locally. See [asset attribution](examples/kiri86/README.md).


### Integration checks

The project-owned [Windows starter](docs/WINDOWS_ENTRY.md) uses the project icon and imports Windows system libraries. Neither third-party executables nor SDK files are bundled with the starter.

The fitted preview, archive diagnostics, atomic saves and startup cache recovery use the existing Python runtime and dependencies. This work adds no package to the installation. The [encoder notices](compiler/prebuilt/NOTICES.md), [license texts](compiler/prebuilt/LICENSES.txt) and matching Rust inputs are checked with the source archive. Integrity checks do not grant permission to redistribute a binary. Review the encoder and its dependencies separately before distribution.

## Alpha distribution

The Windows package retains [encoder notices](docs/ENCODER-NOTICES.txt), [runtime terms](docs/MICROSOFT-RUNTIME.txt) and the separate notices and source references inside the [Vise Forge runtime](https://github.com/zexrox/vise-forge/releases/tag/v0.9.10-forge.19). Studio can use a separately supplied FFmpeg installation for supported reference audio. Its binaries are outside this distribution. See [distribution details](docs/DISTRIBUTION.md) for the corresponding source.
