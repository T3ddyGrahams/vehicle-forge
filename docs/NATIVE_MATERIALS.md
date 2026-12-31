# Native material support

This table describes the [Materials editor](MATERIAL_PREVIEW.md), the compiler and what has actually been checked. The editor keeps the imported model intact. **Edited** uses the saved project overrides. **Original** temporarily shows the source. Neither the comparison switch nor scene settings change a build.

**Readback** means that automated tests inspected generated native texture bindings, pixel blocks or reflected parameters on a locally prepared reference. **Mapped** means the compiler has a conversion path, with the conditions shown. **Studio** means the value can be saved for preview but has no verified independent native mapping. Neither a readback nor a shader name establishes a visual match in gameplay.

## Paint, surface and glass

| Property | Studio and project | Generated vehicle resource | Evidence and limits |
| --- | --- | --- | --- |
| Base RGB | Linear factor, display as sRGB or linear | Multiplies linear diffuse RGB once before sRGB encoding | Readback across all three reference tiers. Texture brightness still affects the result. |
| Primary paint | Shared channel 0 if resolved | Applies RGB to each linked diffuse input | Mapped. Imported paint has previously been observed in gameplay. New edits require a comparison. |
| Secondary paint | Shared channel 1 if resolved | Same conversion as primary | Readback across all three tiers. |
| Additional paint | Channels 2–5 where source selectors resolve | Same conversion as primary | Mapped. A material-local RGBA value overrides shared colour. |
| Imported variation | Applies the chosen original palette to resolved channels as one undoable edit | Saves colours through the same shared channel path | Mapped. Missing indices, unresolved channels and the chrome effect are left alone. No automatic runtime cycling or livery conversion. |
| Metallic | Factor and packed map, linear B | Surface R where a compatible detail sampler is free | Readback. Native surface response may differ from glTF metalness. A GTA specular input takes precedence. |
| Roughness | Factor and packed map, linear G | Surface G on compatible detail tiers | Readback. An authored GTA specular texture owns its own response. |
| GTA specular intensity | Scalar or mapped weight | Source mask times gain, or scalar R with roughness G. An edited gain above 1 uses unit R and the reflected specular mask. | Readback on standard opaque detail tiers. Keeps authored zero. |
| GTA specular texture | Original or replaced linear RGB | Original channels with the source intensity mask | Mapped on compatible opaque tiers. Conflicting UVs fall back to scalars. |
| glTF specular intensity and map | Scalar and alpha weight | No independent slot alongside packed metallic and roughness | Studio. The imported material can still influence classification. |
| Specular colour | Linear RGB | No verified tint parameter | Studio |
| Clearcoat amount and map | Factor and linear R | No independent verified control for coat weight | Studio. A finish role can still select a base surface response. |
| Coat roughness | Scalar | No verified independent field | Studio |
| Normal intensity | Scale when a normal is available | Reflected bumpiness on supported templates | Readback. Unsupported encodings retain geometry normals. |
| Normal texture | Tangent-space normal | Linear BC5 XY on detail templates with a bump input | Mapped. The compiler derives tangents from the effective UVs. |
| Ambient occlusion | Strength and linear R | No verified independent AO input | Studio |
| Glass tint | Linear RGB | Glass diffuse RGB | Readback. The target template controls transmission. |
| Opacity | Linear alpha in RGBA | Diffuse alpha, including any base image alpha | Readback. Opaque shaders may ignore alpha. |
| Opacity texture | Red-channel coverage | Multiplies the glass diffuse alpha on shared UVs | Readback on all three glass tiers. Other roles and preview cutouts have no coverage export. |
| Transparency mode | Opaque, Blend, Mask | Automatic Blend requests glass. Explicit roles take precedence. | Mapped for compatible templates. Incompatible choices are flagged. |
| Alpha cutoff and Mask | Preview threshold | No verified cutout binding | Studio |
| Face culling | Single or double sided | Culling remains template controlled | Studio |
| UV tiling and offsets | Shared transform, applied to all material maps | Baked into native UV coordinates | Mapped. Check conversion notes for incompatible independent sampler coordinates. |
| Texture assignment | Reuse, replace, remove or restore | Embedded project images are resolved into the selected material's owned texture bindings | Mapped. Native tiers may lack a sampler. Unsupported source formats require replacement. |
| Vertex colour | Imported source attribute | Linear RGBA on standard opaque sections, white if absent | Mapped. Native part masks on other families have different meanings. |
| Shader choice | Automatic or explicit role | Requested family resolved against the donor per tier | Readback. New finish choices supply defaults for available metallic and roughness inputs. Explicit numbers take priority. |
| Material copy | New assignment for selected primitives | Independent material slot and bindings | Mapped. Instances of the same mesh share a primitive definition. |

The compiler preserves the existing donor-specific native paint profile where applicable. Other resolved paint colours use the existing diffuse path. A palette selection does not generate a new dynamic native paint catalogue. Reset a material's local RGBA edit to follow the shared paint channel again.

## Emission and projection

| Property | Studio and project | Generated vehicle resource | Evidence and limits |
| --- | --- | --- | --- |
| Emission RGB | Linear colour factor | Emissive sampler on lamp templates | Readback. Explicit region assignments can override this input. |
| Emission intensity | Nonnegative multiplier | Reflected emission multiplier | Readback on supporting lamp tiers. |
| Emissive map | Source, replacement or assigned region mask | Owned emission texture | Mapped where an emission sampler exists. |
| Projected light | Configured emitter or preview estimate | Separate from material emission | See [lighting assignments and emitters](LIGHTING.md). Increasing emission alone does not set beam reach. |
| Camera, selection, sky, exposure, road, temporary lamp states and playback | Viewport preferences or session state | No vehicle export | Studio only |

## How to verify a build

Use **Materials → Conversion → Inspect build…** on the generated `resources/conversion-report.json`. Keep the report, `config.json` and `build-inputs.json` in the same build. Studio compares their recorded digests and the effective material settings. A preview-only role change can make the viewport label differ from the actual compiler plan.

For the tested reference, standard opaque `412da645` and lamps `5a693bbe` have detail inputs at High and Medium. Compatible opaque `476ac73a` fallbacks bind both colours, both specular inputs and both normal inputs. Distant lamps can still be diffuse only. Glass `fa9cc069` remained available on all three tiers. Other donors can resolve differently. The separate two-layer black finish uses its own measured mask and sampler layout. An explicitly declared constant
and an equivalent opaque colour image can both use this path. A single residual corner block in an otherwise
black GTA mesh with a missing specular map can qualify when the final averaged mip remains black. The full
image is preserved. The wheel selector is confined to rim primitives. Manual surface edits take priority.

The conversion report separates the original palette record from the active sRGB factor.
A palette can also tint upholstery or seams. `surfaceResponse` records the source map or scalar,
or an estimated dielectric response when no map can supply one. GTA reflection strength does
not populate Fresnel. A packed paint map is retained for editing. Only compatible authored
scalar controls transfer to standard opaque paint. Paired shaders have no independent Fresnel field.

The [native material tests](../tests/test_material_edits.py) compare one input at a time, read back referenced texture data and examine reflected parameters. [Editor tests](../studio/test_material_editor.py) check selection, shared channels, palette changes, history and restoration. For visual acceptance, compare the same vehicle, camera, environment and light state on the intended runner. Until that comparison is confirmed, the new mappings have resource-level evidence only.
