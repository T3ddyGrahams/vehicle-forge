# Experimental lighting work for [#14](https://github.com/zexrox/vehicle-forge/issues/14)

See [Material and lighting preview](MATERIAL_PREVIEW.md#check-light-groups) to try lamp groups and beam settings before building.

See [native lighting support by property](NATIVE_LIGHTING.md) for what reaches the compiled vehicle and how to inspect a build.

## Updating an existing installation

1. Update Vehicle Forge and restart Studio. This editor and compiler update does not require replacing an already compatible Vise Forge lighting pair.
2. Features such as per-vehicle corona suppression depend on the exact provider. Keep existing approvals separate. Review [compatibility](RUNNER_PROFILES.md) and the [fork lighting notes](https://github.com/zexrox/vise-forge/blob/vise-forge/docs/LIGHTING.md) for historical differences. Never mix provider files.
3. Reopen the existing project, review automatic placements and overrides, then save. Close the runner, recompile, install, regenerate startup and restart. Original source files are still required.

## Native results and limits

Studio and the compiler resolve the same donor-supported lamp joints independently of surface recognition. Both Audi RS6 comparison builds contained the expected headlamp poses and directions in all three LODs. On Vodka 0.7.2 ABI-1 the owner manually adjusted the RS6 low beams in Studio, recompiled and confirmed the projected light moved in gameplay.

**Low and high beams share the same effective in-game position.** Separate Studio settings and serialized joint transforms do not establish independent native projection origins. Dynamic brake brightness on imported surfaces remains unresolved even when projected light responds. Separate DRL, fog and third brake emitters and individual native light output disabling are unverified. These limits apply to both import workflows.

## Studio controls

Open **Lighting** in the sidebar. **Surface**, **Position** and **Projection** share the same viewport. **Live preview** can combine light groups while you edit. **All on** holds available lamps on, **All off** clears them and **Reset** also clears temporary simulation assignments. These switches do not alter project assignments. Use **Cycle lights** to watch the sequence. On shorter windows the three actions stay above the scrolling inspector.

In **Surface**, select surfaces in the
viewport or tree, expand a primitive for individual connected islands, and
Ctrl-select for batch edits. Filter by function or search by material.
Choose role, tint, intensity and mask, then **Apply** and save.
**Exclude** prevents automatic assignment without erasing original emission.
**Restore auto** removes the manual edit. Assignments are source-bound;
review them when replacing geometry. Preview colors are selection aids.

Choose **Position** to edit the current
vehicle directly in the main viewport. Pick a marker or a joint in the
list. Drag the colored axes or plane handles, or enter XYZ in oriented
source units. Ctrl snaps and Shift fine-tunes. On headlamps the green
ring controls yaw and the blue ring controls pitch. The cone starts at
the selected anchor. Its width and length are illustrative. **Mirror edits**
links the opposite side for subsequent edits. Reset, undo and redo work
on both halves of a mirrored edit. Click coincident markers repeatedly to cycle
through them. A linked high beam follows the low beam until you edit its
position or aim separately. Reset restores the link.

The main layout includes up to 14 joints, covering left and right low,
high, tail, stop and reverse lamps plus four indicators. Additional XYZ
edits are available for verified plate, interior, daytime and centre lamp
joints when the selected donor provides them. These stay at their native
placements until edited. Selection does
not require a matching emissive surface. Existing projects resolve saved
positions first, then unique oriented source joints, detected geometry
and fitted reference pivots. Offline estimates are provisional until the
reference is configured. **Use edits** suspends
or restores edits for one joint without deleting them. It does not
switch off native lights. Independent power control and separate center
stop, fog and daytime projectors are unverified. Only headlamps support
aim. Save and recompile for all three LODs.

**Advanced preview** opens a separate source-space preview for the emissive
surface editor. Click a marker or select a group in the list. Drag an axis
or the yaw ring, assign a role or include a mesh/material primitive. Mirror
requires one counterpart of the same role at the same end. Undo and redo apply inside the dialog. Saving the
project persists preview overrides. Night darkens the scene and colored cones
show intended directions. Filter by low, high, tail or brake to isolate markers. These guides do not simulate photometric output.
Auto Configure reports candidates and compilation independently analyzes
the current source. For matched groups the compiler fits lamp anchors
using the vehicle placement matrix and converts to native X, -Z, Y.
Enable **Compile manual XYZ** to use adjusted source coordinates. A
manual displacement may not exceed 0.5 m after fitting. A matched
emitter takes priority over its cover. Unmatched regions cannot move a
joint. Role in this dialog is a preview label. For a uniquely bound low or high
beam, check **Compile yaw and pitch for selected headlamp** for each
desired emitter. Positive yaw aims right, positive pitch aims up. Mirror
copies this setting and reverses yaw. Save and recompile. Projects with
only preview angles keep their existing orientation. Adjust XYZ independently.
If one low beam is identified and there is no separate high beam candidate,
the corresponding high beam follows its anchor and manual aim where supported.
Unmatched assignments generate a compiler warning. Other angles remain guides.
Color, distance, intensity and cone limits have no verified native projector
mapping. The **Surface** intensity changes the lamp material. **Projection** adjusts the simulated light falling on the road and stays in the preview.

The automatic fit weights triangle centers by their projected area along
the vehicle length after hierarchy and orientation transforms. Face normals
are aligned toward the relevant end before averaging for the preview.
Edge-on or degenerate groups retain the bounds fallback. Both edited
and automatic islands use the oriented vehicle midline. Dedicated fog, daytime and center stop joints are not assumed when the
donor lacks them. The simulator can still show a static surface assignment.

The joint translation is computed relative to the donor parent. Local,
inverse bind and available world transforms move together, including the
glass child. This moves the rig anchor. Manual aim rotates the rigid headlamp and updates the
glass child and inverse bind pose. Only neutral joint orientations are
supported. Check the actual beam on the road. The rendered footprint depends
on terrain and the active low or high beam.

## What is written

The compiler resolves node instances in the configured orientation (front
is negative Z), partitions disconnected triangles by side and end within
a primitive, and looks for unique matching joints by name. Ambiguous regions
keep their previous binding. Existing wheel and window paths take precedence.
Lamp sections retain source triangles across LODs to avoid collapsing thin
surfaces. Preflight compares active joint sets across levels and checks the
glass shader and parent for covers. A matching joint does not prove a
functioning emitter. Missing groups are allowed on existing projects.

## Native evidence, build 1.0.2.1

The local Phoenix primary drawable was inspected via its active level/model
tables, material slots and per-vertex joint IDs (stream descriptor slot 8).
High and medium group headlight, high beam, brake, tail, reverse and
indicator joints under shader 03b27476. Their glass children use 389206d1.
Base combines lamp and body geometry under 476ac73a and retains a subset
of covers. The general glTF emission shader 5a693bbe is absent from base.
It is not a verified state-driven headlamp shader. The inspected high
lamp declaration contains channels 0, 4, 9, 20, 24–26, 28–31 and 33.
Their state and texture-mask semantics are unresolved. Do not copy arbitrary
vertices or replace shader IDs in isolation.

Vise Forge exposes group commands in plugins/vise-menu/src/scarlett_runtime.hpp.
Those commands alone do not describe the vehicle's emitter layout. The compiler repositions existing
headlamp joints. It authors no damage map or dynamic material transition.
Compare against an unmodified donor at night, including off, low, high,
brake, reverse, indicators and hazards. Check road illumination separately
from lens brightness, then repeat at each viewing distance and after damage.
Do not infer any of these results from model validity.

## Shared diffuse atlases

When no white emitter is identified, eligible bilateral front regions can
use neutral diffuse highlights to select connected islands. Do not sample
the highlight threshold again as an emission texture. The Audi test source
had no emission channel, and only 242 of over 7,500 sampled vertices per
side survived the old mask. A split-side native test on two imports showed
visible white strips on the geometry-masked side but not on the side with
the old mask and an adjusted cover. Final night captures showed both sides
on both imports. This tests static appearance, not switching or beam aim.
The original diffuse atlas is retained. The distant base shader has no
equivalent emission slot. Inspect false positives and use manual assignments
for ambiguous geometry.

## Shared emissive atlases and GTA V imports

The compiler now qualifies neutral emission using the actual connected front
island's transformed UV triangles. A mixed-color atlas can keep its original
pixels for indicators, rear lights and decorative surfaces while a separate
front material uses a verified grayscale emission mask. The existing measured
native shader color calibration is applied only to qualified neutral variants.
The original textures and explicit material/lighting overrides remain available.
The same code handles GLB/glTF and GTA V conversions.

The original GTA V converter exported all emissive shader materials with white
factors and discarded the per-face light channel; the earlier white LED
calibration therefore did not reach mixed-atlas front lamps, and the intended
rear and indicator colors could be lost. Reimport an older converted GLB from
its original YFT/YTD package when those semantics are missing. Recompilation can
correct a neutral front region, but cannot reliably reconstruct a lost rear
light ID or tint from an entirely neutral image. Current imports retain the
source channel, normalized material tint, diffuse color and verified scalar
emission multiplier. Unsupported HDR color factors retain the previous neutral
fallback and require source review if their intended color is ambiguous.

Source-provided red emission keeps its tint and explicit intensity through the
rear material assignment. Far LODs still use the donor's diffuse-only shader
when the emission shader is unavailable, so their source tint is preserved
without claiming emissive switching. Native dynamic brake surface intensity and
independent DRL, fog and center stop behavior remain separate open research.

### Local integration validation

The installed historical GTA V export was reproduced with the original
converter. Its exterior lamp materials had neutral factors, and all emitted
native shader color multipliers were uncorrected. Reconstructing the converted
GLB from both original resource generations recovered the source lamp IDs and
rear/indicator tint. The shared UV qualification isolated 766 front vertices in
each fresh conversion and 878 in the reconstructed older conversion. The old
conversion still needs the original resources to recover lost rear semantics.

Both converted editions passed all three native tiers. Serialized high and
medium shader buffers contained the existing neutral calibration and the
source scalar emission multiplier. The bound encoded native texture bytes
matched the encoder output in all three tiers; the chosen front images were
neutral, the tail images red and indicator images amber. The base LOD used the
verified diffuse-only fallback with the source tint. A GLB Audi and an
additional Enhanced GTA V SUV compiled and installed alongside the original
package. The unchanged VODKA 0.7.2 ABI-1 host mounted the new packages, and the
native log reported zero pending pipelines in the loaded world. Manual night screenshots of the Enhanced import confirmed red main tail strips,
but four residual violet segments remained. Source channel IDs 12 and 13 locate
reverse-light geometry at the corresponding upper and lower rear positions.
The shared neutral qualification now includes identified reverse emitters and
uses the existing automatic LED emission level for dedicated neutral DRLs.
Serialized high and medium resources verified both calibration bindings and the
higher DRL multiplier; base remains diffuse-only. Actual corrected brightness,
reverse color and state transitions still require manual confirmation.

### Inherited license plate rendering

Independent add-ons inherit the donor plate anchor joints and model settings.
The pinned 1.0.2.1 model schema identifies `plateType` at offset 564 and the
`VPT_NONE` enum (value 3). The startup compiler validates that schema and
sets the option on newly linked add-on definitions only. Original stock records
and intentionally imported plate meshes remain intact. Existing packages retain
their original integrity checks and receive the new policy on startup regeneration.
The local five-add-on startup rebuild read back all five `VPT_NONE` values and
all 327 original plate definitions retained their stock values. The separate
donor `platelight` joint is retained. A subsequent visual report still showed a misplaced plate or plate-related surface. Source inspection established that imported models can also contain their own plate geometry, which must be preserved.

The 1.0.2.1 skeleton lookup at RVA `0x47dc0` uses a power-of-two array of eight-byte key/index entries, linear probing and an empty key of `0xffffffff`. A native path at RVA `0x36a98cc` references `plate_r` and calls this lookup. An experimental private compiler build removed the inherited plate and plate-light name and tag keys from that table, retaining all other entries, bone indices, transforms, fragment groups and imported geometry. All three native tiers were processed. The player reported a crash when spawning the actual rebuilt Enhanced package, with no confirmed rendered result. The lookup modification has been withdrawn from normal compilation while the comparison is investigated. The offline research helper remains available. Structural readback on each of the three Phoenix and Deviant source tiers removed eight lookup keys and preserved every remaining lookup. Independent builds from Legacy, Enhanced and glTF sources passed all three LOD structural checks. The Enhanced comparison retained identical graphics buffers. Native registration was observed after installing the rebuilt packages into the selected runner; the subsequent spawn failed. No visual improvement has been established. The comparison build with the original skeleton lookup spawned successfully. A read-only native inspection of the live visual component (`C16`, visual state count at `+0x854`, array at `+0x858`) found eight active assemblies. The additional plate was identified by its dedicated group `0xa239ac32`, part `0x6fc679ee` and native plate-shader flag `0x200`. The native plate shader update at RVA `0x35c43b0` explicitly selects that flag. The same part was present in the add-on's private appearance array even with `VPT_NONE`. The stock weighted component table identifies 13 distinct variants belonging exclusively to the plate group. Imported plate mesh geometry is independent and remains in the source drawable.

Startup plate policy 2 discovers these variants from the verified native table and omits them from the add-on's appearance selection. Any private weighted plate group is set to the existing null choice. It leaves the original stock model definitions, shared component catalog, bone indices and graphics data intact. Previously compiled packages are still verified against their exact prior startup body and receive policy 2 during startup regeneration. The maintainer confirmed the corrected Enhanced Urus spawns successfully with the unwanted inherited plate gone (VODKA 0.7.2, title 1.0.2.1). Structural staging readback found no native plate variants in all five installed add-ons and preserved the original plate values for all 327 stock models. The complete local regression suite passed 413 tests. Separate plate illumination, additional donors and all gameplay LOD/light states have narrower or pending native evidence. Configurable native plate positioning remains a separate task.

## Rear surfaces (experimental)

The compiler and Lighting page evaluate rear islands in oriented vehicle
space. Color factors and UV samples inform the red classification. An
uncolored strip behind an assembly with red glass is a weaker indication,
so inspect these suggestions before relying on them. Expand a combined
mesh to inspect individual assignments. Exclude a false positive, or use
Restore auto to remove an override. A high center strip is a brake
candidate, not proof of a separate third brake circuit.

Automatic tail materials emit statically where supported. Automatic brake
candidates retain source appearance and may bind a unique brake joint.
Preview braking is a Studio simulation. A manual Brake assignment with
intensity, tint and mask writes static emission, not a brake switch.
Do not infer two independent gains from one shared surface.

A split-side test using local native rear shader and joint data on
imported geometry showed individual points changing during braking,
without reliable illumination across the selected surface. That diagnostic
binding is not used in the compiler. Shared-surface switching, third brake
activation, lights-off behavior and distant emission remain unverified.

### Rear atlas and binding checks

For neutral rear lamp atlases with red lens evidence, the compiler uses
the front LED UV coverage test instead of an individual width cutoff.
Dark backing strips can be wider than every bright vertical segment.
Selected islands keep the source diffuse texture and a separate emission
slot. The rear lens heuristic is not proof of function. Check white reverse
segments on shared atlases, especially where there are no role labels.

In the 1.0.2.1 reference, left stop and position groups under 03b27476
each had 501 vertices. The vertex-value multisets matched for every
stream except position, joint and auxiliary slot 17. This does not
establish a shader switch. A comparison of imported surfaces with
5a693bbe showed suppressed emission on the tail joint and persistent
emission on the brake joint after release. Automatic position emitters
therefore retain the ordinary body binding independently of the rig
anchors. No extra light sources or brake-intensity override are generated.
Manual assignments retain the existing joint behavior.

### Development candidate (Vise Forge 500ac67)

The companion script tick requires a complete current session manifest
matching the installed index. It excludes catalog vehicles and resolves
live instances on every sweep, without retaining entity or lamp addresses.
A second unilateral experiment showed that group 1 also carries a front
pair. Only group 0 and 1 sprite sizes are cleared. Plate and interior
groups are left alone. No fragment rewrite, shader filter or diagnostic
runner is needed. This is a runtime dependency, not an export setting.
Unknown layouts or incomplete sessions disable the adjustment.

On ordinary ABI-1 Vodka 0.7.2, 336 models were valid (327 stock and nine
imports). All nine spawned and were entered, including a fresh Octavia
import. All 54 active primary/secondary lamp instances had zero size
together. With an Audi and Phoenix in the same scene the Audi cycled
through 0, 4 and 6 active lamps with zero size, while six Phoenix sizes
stayed at 1. Captures showed retained white LEDs, rear strips and ground
projection. Emissive geometry can stay visible with projection off.
Individual LOD transitions, all templates, reflections and hazard states
have not been independently certified.

The menu reuses checked memory ranges within a sweep and waits at least
32 ms after each sweep. No diagnostic runner is required. See the
[separate experimental notes](../research/LIGHTING_EVIDENCE.md) for
the unilateral controls and GPU traces.

## Stability comparison

On regular Vodka 0.7.2 ABI-1 the control and candidate used the same
save input and byte-identical eight-package indexes and startup manifests.
Ten runner readings per scene on the porch and with an Audi at the airfield
at night showed 30 FPS and 33.3 ms in both builds. These were capped
samples with live traffic, not a frame-time distribution. A separate spawn
sample reached 41.7 ms. The readings cannot establish uncapped overhead.

A stock Phoenix request timed out in both builds. The control also faulted
at RVA 0x437501 during a second request overlapping a slot release. A
previous candidate run hit the same fault. See [Vise Forge #13](https://github.com/zexrox/vise-forge/issues/13).
A Phoenix vehicle slot was subsequently reused by an imported vehicle
with the correct new ownership and sprite sizes. Lamp instances were
released and reacquired. Full model unloading remains unverified.
