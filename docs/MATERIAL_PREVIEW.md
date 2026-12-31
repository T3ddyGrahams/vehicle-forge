# Material and lighting preview

Open a project, choose **Lit** above the viewport and click a surface. Try **Outline Only** to leave the finish visible while editing. For a quick lighting comparison, choose **Night**, enable the low beams in **Lighting → Live preview**, then use **Frame lights** and switch between dry and wet asphalt.

## Navigate without changing the selection

| Gesture | Result |
| --- | --- |
| Left click, Ctrl-click, click empty space | Select, toggle membership or clear the selection on release |
| Left drag | Orbit once the system drag threshold is crossed |
| Middle or right drag, wheel | Pan or zoom |
| Double-click | Focus |
| Shift + right drag | Turn and elevate the sun independently of the camera |

Crossing the threshold cancels the click even if the pointer returns to its starting point. Zooming or losing focus also cancels a pending pick. This applies when picking lamp regions too. **Wireframe Overlay** is the default selection style. **Outline Only** preserves the surface interior. **Solid Highlight** intentionally tints it.

## Edit a finish

1. Open **Materials** and select a material on the car, in the scene tree or in the inspector. A shared material changes all associated surfaces. To work on one panel, select the desired surfaces of the original material and choose **Independent copy… → Create copy for selection**. Instances of the same mesh still share the primitive assignment.
2. In **Shaders**, keep the automatic choice or search the selector by role or known hash. Check the original shader, requested mapping and warnings under **Conversion details**. Roles such as metal or rubber describe how the compiler should classify a finish. Several roles can resolve to the same native shader. Selecting a finish supplies shared defaults for available metallic and roughness inputs. Explicit numeric values win. Older projects keep their original compiler settings.
3. Use **Paint** for colour and **Surface** for finish, reflection and roughness. Drag a slider or enter a precise value. Choose sRGB for display RGB or linear for shader factors. Alpha is always linear. A resolved paint channel changes linked surfaces together. An explicit local base colour takes precedence. Reset it to follow the shared paint again. When multiple source palettes are available, the **Paint** variant picker applies the resolved channels in one undoable operation. Other channels keep their current colours.
4. Open **Textures**. A missing map was referenced but unavailable. An unassigned slot has no map. Click an available thumbnail to inspect the full image and individual RGBA channels. Reuse an existing image, drop a PNG or JPEG onto a slot, remove the assignment or restore the original. UV scale and offset edit the maps together. The initial values describe the first map. A native tier may use one UV set.
5. Switch between **Edited** and **Original** to compare without discarding changes. Use the individual reset buttons, **Restore**, **Undo** and **Redo** before saving the project. Changing the comparison view does not change the build.

Base colour and emissive RGB are colour data. Normals and masks use linear samples. The glTF metallic-roughness map stores roughness in green and metallic in blue. A GTA specular response may already occupy the native surface slot. The inspector identifies conflicting factors or maps. Check **Texture log** for missing images, unsupported KTX2 or unusable UVs.

### What gets compiled

Use the [native material support matrix](NATIVE_MATERIALS.md) to check each property and the available evidence.

Studio keeps the imported model intact. Project configuration holds material edits, primitive copies, role choices and shared paint changes. Replacement images travel with those edits. Existing projects without edits keep their original inputs. Compilation applies the supported changes before choosing native samplers and building each LOD.

**Conversion details → Inspect build…** reads the compiled `conversion-report.json` in its build folder. Keep the report, configuration and build receipt together. Studio checks their hashes and the material settings before displaying resolved shader hashes by tier. Recompile after changing materials. **Source** and the fitted LODs are interactive previews. The report describes the actual compiler result.

- The native template and LOD determine which maps and parameters survive. A diffuse-only tier can omit normal, surface or lamp detail available at higher tiers.
- A red-channel opacity mask multiplies glass diffuse alpha when UVs match. Opaque materials keep their native coverage rules. Clearcoat controls, specular colour, AO controls, alpha-test cutoff, mask mode and culling are preview approximations. The GTA specular path and the glTF metallic-roughness path compete for the same native slot. Check the material-specific preview-only list.
- Native-only donor components, including donor wheels, may appear only in the game. Use the target runner to confirm final shading, transparency, moving parts and light response.

## Set up the environment

Choose **Photo Studio** for neutral paint, **Outdoor Daylight**, **Overcast** or **Sunset** for natural light, and **Night** or **Road** for projections. Use the sun icon in the floating environment bar to adjust the direct light, tint, temperature, ambient light, environment rotation, exposure, reflection and shadow response. Use the sun direction guide to repeat a lighting angle.

Try **Studio floor**, **Dry asphalt**, **Wet asphalt**, **Concrete**, **Dark road**, **Lane markings** or **No ground**. Ground placement uses tagged wheel contact where available and otherwise falls back to geometry bounds. Adjust the height for unusual fits. Wetness, roughness and markings belong to the preview.

**Load local panorama…** accepts PNG, JPEG, supported Radiance RGBE HDR (−Y +X) or single-part linear RGB EXR. For EXR use full-size half or float scanlines with ZIP, ZIPS or no compression. This reader follows the [OpenEXR file layout](https://openexr.com/en/latest/OpenEXRFileLayout.html).

Studio includes its own procedural environments. Five optional photographic skies are available on request from [Poly Haven under CC0](https://polyhaven.com/license). Studio checks and reuses the downloaded image in the workspace. Neither the local file path nor the environment becomes part of the vehicle.

For local lighting, use a 2:1 panorama or a 6:1 strip ordered +X, −X, +Y, −Y, +Z, −Z. **GTA VI · approximation** is procedural. The local reader has no verified route to a complete native road scene or environment cubemap. No game environment assets or external tools are needed.

## Check light groups

- Open **Lighting → Live preview**. **All on** holds all available groups on for inspection. Combine low beams with tails, brakes with indicators, or hazards with reverse lights. **All off** clears the current states. **Reset** also clears temporary simulation assignments.
- To try an unassigned surface or island, use **Preview only** in Lighting. To save a supported assignment, use **Apply** instead. Project emitter and anchor edits affect placement and aim. Check the source of each group before exporting.
- Use **Frame lights** to view the projection. **Projection** changes the simulated colour, power, range, falloff, cone and direction. Configured emitters and compatible imported spotlights supply data where available. Missing photometry uses adjustable preview estimates. Separate signal segments can animate in inferred order. Playback time is independent of frame rate.
- Environment preferences, camera, selection style, lamp switches, beam adjustments and animation playback never enter compiled resources. Saving a preview-only material control retains the edit for Studio while leaving it out of the native mapping.

## Performance

Start at **Medium**. The lighting budget for **Low**, **Medium** and **High** allows up to 4, 8 and 16 projected lights respectively. With extra projections disabled the budget is two. Sun shadow resolution scales from 512 to 2048 pixels with up to 0, 2 or 3 shadowed lamps. Occlusion is approximate and uses opaque casters. Reduce shadows, reflection quality, filtering, AO, extra lights or bloom individually on slower GPUs. Studio caches the environment and shadow maps so moving the camera alone can reuse them.
