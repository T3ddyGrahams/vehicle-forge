# Native lighting support

Open **Vehicle → Lighting**. **Emissive surfaces** edits visible material regions. **Light emitters** edits native joints. **Lighting simulator** tests an arrangement without changing the saved vehicle. Project changes require saving, recompiling and restarting the runner. See [the controls](LIGHTING.md) and [material support](NATIVE_MATERIALS.md).

**Readback** means generated resource data was checked. **Mapped** means the compiler can write the named data under the stated conditions. **Preview** means Studio models the effect only. A light reaching the ground in Studio does not prove a game projector has the same output.

## Properties

| Property | Studio and project | Generated vehicle resource | Evidence and limits |
| --- | --- | --- | --- |
| Headlight or other bulb colour | Choose a surface tint or edit emissive RGB under Materials. Display RGB is sRGB, project RGB is linear. | Emission texture and tint on compatible detail tiers | Readback. Native static strips were previously visible. Independent control of the colour cast on the road is unverified. |
| Emission strength | Surface intensity or emissive strength | Reflected `emissiveMultiplier` on `5a693bbe` | Readback. This is static surface output, including on brake or indicator surfaces. |
| Texture masks | Solid, source emission, neutral diffuse highlights or local PNG | Separate emission texture per variant. Source maps survive a non-emitting parent material. | Readback for solid, source emission and PNG. Requires compatible UV data for image masks. |
| Emissive geometry | Select a surface or connected island and use **Apply to selection**. | Original triangles use an assigned material variant. The source fingerprint protects edits across reopening. | Mapped. A transparent cover is not an emitter. Choose the surface behind it. |
| Component ownership and group | The selected function and side determine eligible joints. | A unique explicit group takes precedence over automatic candidates. Ambiguous matches can retain static emission without the requested joint. | Mapped. Review warnings for unbound regions. A joint name alone does not establish switching. |
| Position | Edit XYZ in oriented source coordinates. Mirror, undo, reset and suspend are available. | Native joint translation, inverse bind and available world pose, including the matching glass child | Readback. Limit of 0.5 m from the fitted baseline. Earlier gameplay confirmed movement of a low-beam projection on one setup. |
| Direction and orientation | Yaw and pitch on supported headlamps | Joint rotation and matching descriptor, inverse bind and world transforms | Readback. Neutral rigid mounts only. A separately positioned nested signal keeps its own pose. No independent roll mapping. |
| Low and high beams | Native positions and aim when joints exist. Linked high beams follow low beams until overridden. | Separate joint data where present | Readback. Earlier gameplay showed a shared effective origin. The two preview patterns are approximations. |
| Projected colour and temperature | Simulator temperature or inferred surface colour | No independent projector colour field verified | Preview. Returning to **Source** restores the simulated input colour. |
| Projected power and bulb gain | Beam settings | No verified projector power field | Preview. Use saved emission strength separately for the visible bulb. |
| Range, falloff and attenuation | Beam settings | No verified native distance or attenuation fields | Preview. Imported glTF spotlights can provide range and intensity. |
| Inner and outer angles, spread, cutoff | Beam settings and beam type | No verified native cone or cutoff field | Preview. Saved emitter yaw and pitch orient a joint. They do not narrow its beam. |
| Playback speed, blink rate and sequential signals | Time-based simulation with separate segments when present | No timing changes in the package | Preview. Native timing remains under game control. |

## Lamp functions

| Function | Persistent editing and native mapping | What still requires gameplay confirmation |
| --- | --- | --- |
| Front and rear fog | Fog surface assignment and static emission. Simulated direction depends on the end of the vehicle. | No dedicated verified fog projector. |
| Daytime running | Static emission. Optional `drlight_lf` and `drlight_rf` XYZ on matching donors. | Switching and daytime visibility. |
| Tail | Left and right lamp anchors. Automatic static tail surfaces retain body binding. Optional `taillight_m` XYZ. | Brightness and state transitions. |
| Brake | Static surface edits and available left, right or optional centre `brakelight_m` positions. Automatic detection avoids creating a permanently lit stop signal. | Dynamic intensity and separate centre activation. A manual static edit can remain visible after release. |
| Reverse | Reversing lamp joints where present and surface edits | Gear-dependent switching and projected intensity. |
| Left and right indicators | Front and rear assignments resolve sides from oriented geometry. Side repeater edits affect static surfaces. | Individual switching and native flash timing. |
| Hazard and parking lights | Combined simulator states | No new persistent activation or hazard controller. |
| Licence plate | Optional `platelight` and `platelight1` positions. No alteration of plate lookup, identity or selection. | Actual plate illumination. |
| Interior | Optional `interiorlight` position | Cabin output, colour and activation. |

Extra XYZ controls appear only for a unique named joint with its own matching glass child and no other children. Without an explicit active edit the compiler leaves that assembly in its original pose. Missing donor joints stay unavailable. The supported reference sets differ even within one game build.

## Checking a build

Inspect `resources/conversion-report.json`. Each tier records `lampJoints` with native positions, owner keys and the headlamp forward vectors read from the compiled pose. Material entries record generated shader hashes, textures and reflected constants. The simulator never writes active states, temperatures, animation settings, road surfaces or scene lighting to these resources.

Controlled local checks on build 1.0.2.1 compared the Phoenix, Deviant, Schafter3 and Itali RSX references across High, Medium and Base. Varying one position axis or aim angle at a time preserved the separate indicator position. Extra XYZ edits moved only the intended assembly and disabling the edit restored the original bytes. Changing the static colour altered the generated emission texture. The generic `5a693bbe` surface also uses a vertex colour stream. Copying that stream from the first chassis vertex gave every tested light the same red mask, even with an amber emission map. The compiler now reads the matching emission template for the current detail level, preferring the matching joint where available. A generated neutral value is used only when there is no corresponding sample. Correcting the vertex stream alone left the front lamps red in the daytime comparison. The compiler now sets the reflected three-channel `emissiveGammaExponent` to unity for its sRGB emission maps. This avoids a second power curve on the decoded sample. A controlled in-game test on LMB 0.8.1 compared the same geometry, mask, amber colour and intensity. The corrected surface appeared orange at night. Daylight, lens reflections and exposure still influence its appearance. This test covers the visible surface only. Changing strength alone altered the multiplier and kept the same texture. All four Base templates used diffuse-only `476ac73a` with no independent emission channel. The distinct state-driven native shader `03b27476` has unresolved vertex and mask semantics. No shader ID substitution or new runtime hook is used.
