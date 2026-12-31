# Import GTA V Vehicle

Use only trusted mods you have permission to convert. The generated GLB contains
model and texture data. Keep it, the project and any packages private unless
their licenses explicitly allow sharing. No game installation, keys or online
service are used to read OPEN mod DLCs.

## Local reader setup

Drop a ZIP, OPEN RPF or extracted folder on Studio. For a RAR that Windows cannot open, extract it first. Select a model when the archive contains several. Keep the matching base, high-detail model, dictionaries and metadata together. **System → GTA V Import** should report **Built in**. If it fails, re-extract the full source and check the editor libraries. No reader installation, .NET SDK or CodeWalker dependency is needed.

## Conversion scope

The Python reader in `studio/gta5_reader.py` and `studio/gta5_records.py` reads supported PC RSC7 fragment versions 162 and 171 with same-edition dictionaries 13 and 5. Layout references include the [OpenRage record definitions](https://github.com/ragetools/openrage/tree/5f5c0d5dd4e38c6938434a289377b9694ededafc/crates/io/or-io/src/gta5) and [MIT notice](../compiler/OpenRage-LICENSE.txt). The reader checks page sizes and references and keeps texture filenames independent of embedded names. The converter reads the highest usable detail tier of each drawable and records available tiers. The native compiler produces its own LODs.

The source path supports triangle lists, selected PC vertex layouts, 16-bit indices and common BC and raw texture formats. Unsupported geometry or damaged resources can stop conversion. Unknown shader parameters retain identifiers where available. Missing or unsupported textures cannot be reconstructed. Provide authorized shared dictionaries and inspect the material report. Encrypted content is outside this workflow.

The shared pipeline carries variation and paint-channel metadata through to native appearance, resolves eligible dictionary inputs, separates tyre and rim roles, and handles wheel, disc and caliper replacement per component. **Donor Wheels** keeps the original assembly. **Imported Wheels** retains compatible native equivalents for unavailable components. Validate each wheel mode, axle, steering, lighting and LOD on the actual target. Source materials and Studio shading are approximations of the native result.
The shared material review reports competing name hints and metallic surfaces labeled as nonmetal. It keeps intentional dark factors and explicit role overrides. A texture transform can select a different UV set. The compiler and report use that effective channel. A conflicting metallic/roughness map falls back to the source factors, with a diagnostic. Check the original maps before changing the role.

### Input and output contract

For an authorized fixture, keep the base YFT, its matching `_hi` companion, YTD dictionaries, vehicle metadata, variations and handling records together. An add-on may own these records. A replacement may rely on external stock data. Studio uses the selected DLC, the matching stream/data pair or the loose model folder and its data subfolder. Sibling DLCs and nested archives do not supply implicit dependencies. When a package contains multiple variants with identical geometry and base textures, distinct sidecar records keep them selectable. Duplicate identical paint records are safe. Conflicting sets require a narrower source selection.

The editable project's `gta5.sourceDependencies` records a matching vehicle entry or `replacement-or-incomplete`, explicitly referenced dictionaries that are absent in this edition, a missing handling ID and conflicting paint sets. The import log explains how to supply missing resources. A missing vehicle record alone cannot prove that a mod is a replacement. A dictionary reference can be absent while embedded textures satisfy all active samplers. Consult `missingTextures` and `ambiguousTextures` separately.

| Source record | Editable result | Native boundary |
|---|---|---|
| Fragment geometry, surface and transform | GLB primitives, UVs and material slots under transformed nodes | Geometry compiler packs supported draw data against the chosen template |
| Bones, wheel markers and moving panels | Local hierarchy, pivots, owner and component hints | Supported bindings map onto compatible native joints. Unknown motion is unverified. |
| High-detail resource and lower-detail meshes | Companions stay with the base model. Inspect available geometry in Studio. | Check all three generated native tiers. A GTA V LOD does not imply a matching target distance or triangle budget. |
| Embedded and external textures, shader parameters and colour variation | Source texture references, material metadata, channel selection and unresolved dependency diagnostics | Supported native finishes, owned texture dictionaries and mip levels. Missing maps cannot be recovered from colour indices. |

Keep all extracted files private. Earlier VODKA 0.9.0 comparisons showed distinct orange and brown body paint on converted models. The user reported improved material response. This does not establish parity for dark rims, every lamp, brake motion or all LODs.

## Lighting compatibility

Reimport GTA V models converted by earlier Studio versions if their original
lamp IDs or colors are missing. Some early converted GLBs contain only neutral
emissive factors, even when the YFT defines red or amber lights. Studio warns
when it detects this old representation. The current reader preserves the
source's normalized diffuse/emission tint, scalar emissive multiplier and light
channel. GLB compilation shares the UV-local neutral-light qualification and
native shader calibration with the GTA V workflow. No separate lighting
compiler or model-specific color assignment is required. See [lighting](LIGHTING.md)
for current native validation and remaining dynamic-light limitations.

## Shared dictionaries

The selected DLC's model dictionary, declared TXD parents and resident
dictionary take precedence over additional dictionaries. Embedded fragment
textures are read first. Studio can read additional authorized same-edition resources through the `VEHICLE_FORGE_GTAV_TEXTURES` environment variable.

Use dedicated authorized folders, YTD files or readable mod packages.
Do not point at an entire game installation. Discovery observes the same
archive limits as mod import and caps selected reader inputs at 1 GiB.
Keep same-name dictionaries unambiguous. Additional dictionaries must
match the selected resource generation. The first matching texture wins.
If a name remains unresolved, check the import log, add its supplying
dictionary, restart Studio and import again. Recompiling an existing GLB
cannot restore absent texture bytes. Runtime display textures may lack a
static equivalent.

## Import

Use **Archive or DLC package** for ZIP, RAR or OPEN RPF inputs. Discovery
also examines nested archives. For loose YFT/YTD files choose **Extracted
mod folder**. A DLC add-on can provide its own metadata and texture links.
A replacement mod may assume stock dictionaries, handling and names that
are absent from the package. Check these dependencies and give the project
a new identifier. Neither input mode installs a replacement over a stock model.


1. Choose **File > Import GTA V Vehicle** or drop a RAR, ZIP, OPEN dlc.rpf or extracted mod folder onto Studio. **Import vehicle** also accepts supported archives.
2. Studio opens a unique match directly. A matching high-detail fragment belongs to its base vehicle.
   Identical replacement fragments with matching dictionaries can be grouped with the add-on.
   Matching DLC editions prefer the more complete set and then Enhanced. Different handling or
   variation records can require a choice. Use the **Advanced** archive or folder option in
   **File > Import GTA V Vehicle** to choose a variant yourself. The list uses YFT resource versions.
   For ambiguous duplicates select an individual DLC. Keep vehicles.meta,
   handling.meta and associated YTDs together. Optional shared textures must
   come from authorized local inputs.
3. Open the converted project from the vehicle library using its **GTA V** filter. **Material Preview** uses the converted GLB, including any missing-map fallbacks. Use **Texture log** for warnings. It approximates native rendering. See [shared dictionaries](#shared-dictionaries) for recovery.
   Review the project under the local VehicleForge Projects directory. Replace
   game label tokens with display names and enter authorship and license details.
   Review the Build log for missing textures. Inspect wheel anchors, materials,
   lights, seats and model identity before compiling. Save any adjustments.
4. In **Wheels & Suspension > Wheel Source**, choose **Use imported wheels** for four
   separate wheel roots or **Use donor wheels** for the complete native assembly.
   Donor mode excludes the source wheels and associated hub and brake meshes.
   Each new donor-wheel package carries the donor's wheel dimensions under
   the add-on's own identity. The compiler verifies the original wheel frames
   on every tier. Recompiling ignores the old right-side socket flip and
   the automatic brake scale of 0.4. Other saved scales remain explicit overrides. **Fit Brakes
   to Wheels** restores the donor dimensions.
   Compatibility recovery requires donor wheels. Enable source guides to see hub
   positions and estimated dimensions. Final donor parts appear in the game.

   Imported mode fits each assembly uniformly about its wheel anchor. The shared
   compiler checks joint names and the geometry of unnamed rings before simplifying
   any LOD. Tyres, rims and discs use the rolling joint. Calipers use the separate
   joint under the same suspension parent. Each package lists its replacements in
   `importedWheelAssembly`. Both single and combined startup profiles omit those
   components from the add-on's fixed and weighted selections. Stock profiles and
   older packages retain their original selection.

   The wheel mount table is independent of visible components. Compiling a
   complete rim and tyre replacement retains the original per-corner dimensions
   under the add-on identity, including brake width and radius. This prevents
   oversized fallback brakes. Each retained brake uses the same measured rim
   and tyre clearance across all detail levels. Existing packages that replace
   all four component families gain the missing dimensions on the next startup
   preparation. For an older rim and tyre package retaining a donor disc or
   caliper, use **Compile & Install** to replace its baked legacy scale.

   The current donor selects each component type across all four corners. A missing
   caliper therefore keeps the native calipers on all four wheels and excludes any
   partial imported set. Other complete component types remain eligible. A fused
   rim and tyre must be usable together. Ambiguous meshes can still be misclassified.
   Inspect both axles and use donor wheels if the source lacks a complete rolling set.
   Wheel simplification works around each hub and checks triangle and UV winding.
   The shared compiler checks that the mesh shader reads joint indices at the
   same width as the vertex data, including 16-bit indices in lower LODs.
   Recompile and reinstall existing packages to regenerate their meshlet headers.
   Check the right front rim, wheel rotation, steering and overlap on both sides.
   Reimport older conversions to recover missing source geometry.
5. Use the standard native prerequisites and Compile + Install. Choose distinct
   identifiers if installing both editions of one model. Stock ID checks still apply.

## What to verify in-game

Compare both wheel modes on the same vehicle. Check for extra rims on both sides, front and
rear axle fit, tyre contact, steering at both locks, reverse rotation and suspension over a bump.
Roll slowly and check that disc markings rotate with the rim while the caliper stays
aligned with the steering knuckle. Check for overlapping brakes through the spokes.
Move the camera back through the LOD transitions. Check dark surfaces for changing
reflections, then compare paint, glass and lights during the day and at night.
The compiled bindings and startup selections require separate gameplay confirmation.

## Conversion limits

- Selects the highest available drawable in the preferred high fragment. Studio
  generates three new LODs. Source lower tiers are not reproduced exactly.
- The GLB represents the bind pose, hierarchy and joint pivots. Skinned triangles
  are grouped by dominant joints. This is a rigid approximation. Wheels can use
  shared left/right drawables and separate axle meshes. Check the preview and
  select native wheels if necessary. A single shared wheel can serve the other axle only
  with matching front and rear scales and matching physics disc dimensions. Separate
  front and rear meshes keep their own geometry. The experimental Deviant profile still
  requires native wheels.
- Diffuse, specular and bump images use the top mip. UV sets 0 and 1 are retained.
  Opaque GTA V surfaces use the source's linear specular texture, intensity mask
  and compatible normal map on the high and medium detail shaders. The compiler
  keeps authored Fresnel separate from the environment multiplier. Compatible base
  templates receive both sets of surface inputs. A distant shader may have no
  independent Fresnel control. Recompiling can reuse an unambiguous texture already
  embedded in that same model or use the available source scalars.
  To recover missing textures, use **File → Refresh GTA V textures as a copy**
  with the original archive (including a supported 7z archive) or extracted folder
  and the matching dictionaries. Studio checks the fragment hashes, edition,
  palette and slot layout before transferring edits into a new project. Indexed
  texture edits need a unique match by content. The original project stays in place.
  This copy keeps the model ID, so installing it updates the same vehicle.
  Paint, glass and lamp shaders are approximated with glTF materials and the
  existing SDK classifiers. Missing shared textures, tint channels, decals and
  complex shaders can change appearance. Check lighting manually.
  Ordered palette indices, shader controls, source vertex masks and collision bounds are
  retained as source metadata. Recompile existing Forge imports to use the first authored
  colour variation. Supported matDiffuseColor selectors resolve through the
  [stock palette](https://github.com/DurtyFree/gta-v-data-dumps/blob/903e799d411904c0149af5d4d31ab07b5996a0a9/vehicleColors.json).
  The corresponding linear factors tint the native diffuse texture once. The package
  records the index and sRGB value in materials[].sourcePaint. Explicit factors and
  emissive materials keep their existing appearance inputs. Missing selectors, chrome
  and unknown indices retain their previous fallback. Custom palettes, random paint
  selection at spawn, distinct pearl effects, clear coat and paint masks are unverified.
  Specular falloff is converted to approximate roughness.
- The texture helper now handles the seventh 4 KiB tail level in portrait BC3 and BC5
  textures. It checks the last compressed block after packing alongside the earlier
  levels. Rebuild the encoder when updating an older development checkout.
- Seat joints are preview hints. The compiler retains its existing steering,
  seat, animation, lighting, glass and collision limitations. GTA V collision,
  damage, door scripts and skinning are not copied into the game.
- Independent handling uses the SDK donor. Only mass within the compiler's
  bounds is imported automatically. Other source values remain reference data.
  Only recognized class symbols are mapped.
- No encrypted archives, arbitrary scripts or mod installers are executed.
  Archive limits are 512 MiB per member, 2 GiB cumulative expanded input
  and eight nesting levels. Select a smaller extracted folder if needed.
  The external binary parser is not sandboxed. Never import untrusted files.

## Lighting and migration

The converter splits emissive triangles using the GTA V light-function byte
in vertex color alpha. It preserves diffuse UVs and colored maps. Neutral
headlight and front auxiliary masks get separate grayscale emission images,
including when they share an atlas with indicators. The existing Lighting
tab and material overrides still take precedence. Ambiguous channels,
unassigned brake lights and runtime intensity changes need visual review.
This does not implement a dynamic brake-light shader.

Reimport older GTA V sources into a new project for channel data and texture
resolution. Preserve the old project and transfer custom edits deliberately.
Existing GLB projects do not require migration.

## Initial local validation

Both Legacy and Enhanced resources from two independent mod archives converted
to GLB. The native run used the Legacy Urus SE and Enhanced Fortuner together
with the existing GLB Kestrel on Vodka 0.7.2 ABI-1. All 330 models passed the
registry check. Both imports spawned, were entered and drove. Contact with props
and another vehicle did not crash the session. This is a smoke test only.

The tested builds used the default donor class before the class-symbol mapping
was added. Both had private handling records, one with an in-range mass.
The game labels were edited for the test. Some shared textures were absent.
The Urus showed a purple tint on some lamps, and neither model had unambiguous
breakable window matches. Exact wheel fit, articulated panels, independent
per-light transitions, physics parity and sustained crash resistance remain
unverified. Do not infer native coverage of the other editions from GLB conversion.

### Follow-up on Vodka 0.7.2 ABI-1

A fresh conversion of a Legacy SUV, an Enhanced SUV and a previously unseen
Skyline R33 ZIP ran alongside the GLB Kestrel. The Skyline package had both
FiveM and DLC layouts. The DLC import needed no model edits. The registry
reported all 327 original models and four add-ons valid across a restart.
All four spawned, were entered and moved. The earlier purple Urus tint was
absent in the sampled views. These checks do not certify every light state,
seat or wheel alignment. Missing shared dictionaries still affect appearance.

**Collision stability is unresolved.** The Skyline drove after vehicle contact.
One session stopped rendering on a subsequent teleport. A separate session
ended with an access violation at title RVA `0x1C3A4DE` after reversing
Kestrel into the Skyline. Timing alone does not identify a faulty asset or
establish that the impact caused the exception. Damage physics, breakable
glass and panel articulation remain experimental.

A third session repeated Kestrel reversing into the Skyline without a return
teleport. Kestrel rolled over and the session continued. This did not reproduce
the fault or explain the previous crash.

### Collision comparison

The isolated access violation at `0x1C3A4DE` was not reproducible in the
follow-up runs. For the control, the public compiler at `7db6274` consumed
the same intermediate GLBs and project settings as `daa3b96`. The control
also survived Kestrel reversing into the Skyline. Handling and vehicle-info
files matched for all four vehicles. Kestrel fragments matched byte for byte.
Skyline differences across the three tiers were confined to rear lamp joint
transforms. Neither a fix nor a pre-existing runtime fault has been established.

Track [import compatibility](https://github.com/zexrox/vehicle-forge/issues/12),
[collision fit](https://github.com/zexrox/vehicle-forge/issues/16) and
[damage and detachment](https://github.com/zexrox/vehicle-forge/issues/24)
separately. These links do not attribute the crash to either subsystem.
