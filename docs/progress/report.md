# Development progress

**66 of 116 criteria met (57%)** · Native observations cover 28 of 75 applicable criteria.

[Illustrated Quick Start](../../docs/QUICK_START.md) · [Compatibility](../../docs/RUNNER_PROFILES.md) · [Roadmap](../../ROADMAP.md) · [Credits](../../CREDITS.md)

The local source preview awaits approval. After publication use [GitHub Code → Download ZIP](https://github.com/zexrox/vehicle-forge/archive/refs/heads/main.zip). Upgrades use fresh extraction. The built-in reader supports selected OPEN GTA V vehicle layouts. Existing converted projects and GLB/glTF remain available.

Unpublished working tree based on [b1e9ac99ed776ff8d0f39dbb6f35a5ddfc552cde](https://github.com/zexrox/vehicle-forge/commit/b1e9ac99ed776ff8d0f39dbb6f35a5ddfc552cde).
Registry base [b1e9ac99ed776ff8d0f39dbb6f35a5ddfc552cde](https://github.com/zexrox/vehicle-forge/commit/b1e9ac99ed776ff8d0f39dbb6f35a5ddfc552cde).
Last green CI unavailable.

Regression status: incomplete (no per-test results)

[Dashboard](dashboard.svg) · [Methodology](../../docs/PROGRESS.md)

Every criterion has equal weight. Historical native observations apply to the documented vehicle, provider and build. The percentages measure implementation coverage. They do not predict release readiness.

## Category totals

- **Native vehicle registration** · 50% (2/4) · Native 2/4
- **Geometry and LODs** · 50% (2/4) · Native 1/3
- **Materials, textures and shaders** · 86% (6/7) · Native 2/3
- **Lighting and emissive materials** · 70% (7/10) · Native 5/9
- **Vehicle animations** · 60% (3/5) · Native 2/4
- **Steering wheel animation** · 80% (4/5) · Native 1/2
- **Seats and occupant positioning** · 60% (3/5) · Native 2/4
- **Inverse kinematics and hand placement** · 25% (1/4) · Native 1/4
- **Wheels and suspension** · 50% (3/6) · Native 1/4
- **Handling and driving physics** · 50% (2/4) · Native 1/3
- **Collision geometry** · 50% (2/4) · Native 2/4
- **Physical damage and deformation** · 0% (0/5) · Native 0/5
- **Tuning and customization** · 20% (1/5) · Native 0/4
- **Custom vehicle audio** · 0% (0/2) · Native 0/2
- **GTA V vehicle import** · 50% (3/6) · Native 0/3
- **GLB/glTF import** · 75% (3/4) · Native 1/2
- **Existing vehicle editing and replacement** · 0% (0/2) · Native 0/2
- **Donor vehicle compatibility** · 60% (3/5) · Native 1/3
- **Runner compatibility** · 64% (7/11) · Native 5/9
- **Studio functionality and usability** · 90% (9/10) · Native n/a
- **Package management and installation** · 63% (5/8) · Native 1/1

## Native vehicle registration

### Unique add-on model identity and stock registry preservation

**Native gameplay validated** · Recorded evidence (no current test results). Recorded state was native gameplay validated.

Both original runners reached 333 definitions with six independent add-ons and 327 unchanged original records. **Native scope** — Title 1.0.2.1 with Vise Forge, original VODKA 0.9.0 and standard LMB 0.8.1. Earlier VODKA versions used different players. · [docs/RELEASE.md](../../docs/RELEASE.md) · [docs/ORIGINAL_RUNNERS.md](../../docs/ORIGINAL_RUNNERS.md) · [`test_stable_keys`](../../tests/test_identity.py)

### Register, spawn, enter and drive independent add-on

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Both hosts logged six spawns and entries. The tester confirmed driving and exiting both C63 configurations, Urus, Fortuner, Schafter3 and Itali RSX. Earlier reference tests used Kiri and Kestrel. **Native scope** — Original VODKA 0.9.0 and LARP More Better 0.8.1 on title 1.0.2.1, Vehicle Forge 3a1a8327 with Vise Forge 0.9.10-forge.1 (runtime 71e2af12). Six local add-ons per session alongside 327 original identities. · [docs/RELEASE.md](../../docs/RELEASE.md) · [docs/ORIGINAL_RUNNERS.md](../../docs/ORIGINAL_RUNNERS.md)

### Repeatable safe retirement, unloading and entity lifecycle

**In development** · Documented evidence. Recorded state was in development.

Unload and stale-reference handling remain incomplete. · [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) · [vise-forge#5](https://github.com/zexrox/vise-forge/issues/5) · [vise-forge#13](https://github.com/zexrox/vise-forge/issues/13)

### Native localized vehicle names across languages

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Validated Unicode display boundaries, deterministic default labels, exact legacy text and add-on key conflicts offline. Language selection, engine lookup and additive registration remain open. · [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) · [compiler/identity_text.py](../../compiler/identity_text.py) · [vehicle_runtime/library.py](../../vehicle_runtime/library.py) · [`test_unicode_prefix_migration_and_preview`](../../tests/test_identity.py) · [`test_legacy_labels_require_exact_manifest`](../../tests/test_identity.py) · [`test_label_set_is_order_independent_and_utf8`](../../tests/test_identity.py) · [`test_local_text_conflict_before_unbound_install`](../../tests/test_package_preflight.py) · [#21](https://github.com/zexrox/vehicle-forge/issues/21)

## Geometry and LODs

### Compile source geometry to native vertex/index streams

**Native gameplay validated** · Recorded evidence (no current test results). Recorded state was native gameplay validated.

Reference compiled and rendered in game. **Native scope** — Title 1.0.2.1 / VODKA 0.8.1 Kiri reference; rendered compiled vehicle, full LOD transition excluded. · [docs/RELEASE.md](../../docs/RELEASE.md) · [`test_native_buffers_resolve_and_meshlets_reproduce_input`](../../tests/test_glb_geometry.py)

### Compile and structurally validate three LODs (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Geometry, palette and tier checks; no complete transition gameplay acceptance. · [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) · [`test_different_joints_and_lods`](../../tests/test_native_palette.py) · [`test_lod_mismatch`](../../tests/test_native_preflight.py)

### Verify visual LOD transitions across diverse models

**In development** · Documented evidence. Recorded state was in development.

Complete native transition verification remains open. · [docs/RELEASE.md](../../docs/RELEASE.md) · [#15](https://github.com/zexrox/vehicle-forge/issues/15)

### Adaptive geometry reduction and native streaming budgets

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Progressive, topology-aware reduction preserves separate sheets and small sections at greater vertex cost. GPU costs, memory and native transitions remain unmeasured. · [ROADMAP.md](../../ROADMAP.md) · [compiler/complex_drawable.py](../../compiler/complex_drawable.py) · [compiler/wheel_lod.py](../../compiler/wheel_lod.py) · [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) · [`test_lod_keeps_separate_panel_faces_and_tiny_fixed_trim`](../../tests/test_panels.py) · [`test_lod_does_not_flatten_a_nonzero_uv_triangle`](../../tests/test_wheel_shader.py) · [`test_lod_keeps_tiny_trim_in_the_same_primitive_as_a_large_surface`](../../tests/test_wheel_shader.py) · [#25](https://github.com/zexrox/vehicle-forge/issues/25) · [#33](https://github.com/zexrox/vehicle-forge/issues/33)

## Materials, textures and shaders

### Map source colors, UVs and supported textures (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Synthetic UV, native material and channel tests. · [docs/GTA-V.md](../../docs/GTA-V.md) · [`test_scale_rotate_offset`](../../tests/test_material_uv.py) · [`test_uv_frames`](../../tests/test_automotive.py)

### Automatic supported material classification and overrides (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Classification tests cover conflicting hints, explicit choices, material maps and transformed UV selection. Native appearance through detail and lighting changes requires separate comparisons. · [ROADMAP.md](../../ROADMAP.md) · [docs/GTA-V.md](../../docs/GTA-V.md) · [compiler/automotive.py](../../compiler/automotive.py) · [`test_materials`](../../tests/test_import_rules.py) · [`test_strong_physical_signals`](../../tests/test_automotive.py) · [`test_conflicting_material_names_and_independent_maps`](../../tests/test_automotive.py) · [`test_invalid_texture_coordinate_never_aliases_another_channel`](../../tests/test_automotive.py) · [#11](https://github.com/zexrox/vehicle-forge/issues/11)

### Native rendering of compiled textured reference vehicle

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Kiri native render and documented GTA V conversion; scope is reference builds. **Native scope** — VODKA 0.8.1 Kiri and 0.7.2 Legacy Urus / Enhanced Fortuner; shared texture gaps and visual parity excluded. · [docs/RELEASE.md](../../docs/RELEASE.md) · [docs/GTA-V.md](../../docs/GTA-V.md)

### Native paint, glass, reflection and texture parity across diverse lighting/LODs

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Authored surface response, specular gain and compatible glass coverage verified by native readback. Preview-only controls, missing channels at lower detail and visual limits are listed per property. · [ROADMAP.md](../../ROADMAP.md) · [docs/NATIVE_MATERIALS.md](../../docs/NATIVE_MATERIALS.md) · [compiler/material_edits.py](../../compiler/material_edits.py) · [`test_native_single_variable_material_pairs`](../../tests/test_material_edits.py) · [`test_scalar_specular_gain_is_applied_once_on_an_authored_gta_surface`](../../tests/test_material_edits.py) · [`test_glass_coverage_is_linear_uv_compatible_and_keeps_source_colour`](../../tests/test_material_edits.py) · [#11](https://github.com/zexrox/vehicle-forge/issues/11)

### Preserve visible glass and avoid invalid material/section links (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Glass remapping and preflight tests; projectile interaction tracked separately. · [docs/GTA-V.md](../../docs/GTA-V.md) · [`test_writer_and_section_filter_keep_both_levels_in_sync`](../../tests/test_vehicle_glass.py) · [#22](https://github.com/zexrox/vehicle-forge/issues/22)

### Select compatible finishes and isolate source texture slots (offline)

**Implemented** · Recorded evidence (no current test results). Recorded state was implemented.

Response and component data guide native selection and detail normal mapping. Rendering parity remains separate. · [tests/test_native_finishes.py](../../tests/test_native_finishes.py) · [docs/GTA-V.md](../../docs/GTA-V.md) · [`test_both_rigid_layers_own_the_same_source_inputs`](../../tests/test_native_finishes.py) · [`test_never_replace_authored_bump_or_its_coordinates`](../../tests/test_gta5_detail_normals.py) · [#11](https://github.com/zexrox/vehicle-forge/issues/11)

### Preserve distinct source paint variations on tested conversions

**Native gameplay validated** · Recorded evidence (no current test results). Recorded state was native gameplay validated.

Previous tester observed distinct orange and brown vehicles. The new reader preserves the corresponding palette selections in local conversion tests. **Native scope** — Earlier VODKA 0.9.0 gameplay on converted Urus and Fortuner only. Exact converter revision unavailable. · [docs/GTA-V.md](../../docs/GTA-V.md) · [tests/test_gta5_paint.py](../../tests/test_gta5_paint.py) · [`test_legacy_and_enhanced_swatches_survive_native_factor_bake`](../../tests/test_gta5_paint.py) · [#11](https://github.com/zexrox/vehicle-forge/issues/11)

## Lighting and emissive materials

### Neutral-white front LED geometry with preserved colored surfaces

**Native gameplay validated** · Recorded evidence (no current test results). Recorded state was native gameplay validated.

Split-side native visual tests; synthetic shared atlas and color preservation checks. **Native scope** — Title 1.0.2.1 / regular VODKA 0.7.2 isolated comparison; matched front regions and split-side native captures in lighting notes. · [docs/LIGHTING.md](../../docs/LIGHTING.md) · [`test_preserve_other_lights`](../../tests/test_white_led.py) · [`test_bilateral_atlas_uses_geometry_as_emission_mask`](../../tests/test_white_led.py) · [#14](https://github.com/zexrox/vehicle-forge/issues/14)

### Red rear LED surface illumination

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Native captures show rear strips; dynamic intensity separate. **Native scope** — Title 1.0.2.1 / regular ABI-1 VODKA 0.7.2; native captures of imported red strips; dynamic brake surfaces excluded. · [docs/LIGHTING.md](../../docs/LIGHTING.md) · [#14](https://github.com/zexrox/vehicle-forge/issues/14)

### Automatic emitter anchors and native manual low-beam displacement

**Native gameplay validated** · Recorded evidence (no current test results). Recorded state was native gameplay validated.

VODKA 0.7.2 Audi manual low-beam displacement confirmed; direction serialized and checked, separate in-game direction/independent high-beam validation remains narrower. **Native scope** — Title 1.0.2.1 / VODKA 0.7.2 ABI-1; Audi RS6 manual low-beam position confirmed by maintainer, serialized directions checked separately. · [docs/LIGHTING.md](../../docs/LIGHTING.md) · [`test_rotated_parent_and_cover_follow_translation`](../../tests/test_lamp_pose.py) · [#14#issuecomment-7875602235](https://github.com/zexrox/vehicle-forge/issues/14#issuecomment-7875602235)

### Suppress donor light sprites while retaining projection

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Nine imported vehicles including unseen Octavia; scope of state/LOD coverage limited. **Native scope** — Title 1.0.2.1 / regular VODKA 0.7.2 ABI-1; nine add-ons and stock reference in first lighting milestone, separate state coverage incomplete. · [docs/LIGHTING.md](../../docs/LIGHTING.md) · [#14#issuecomment-7869613308](https://github.com/zexrox/vehicle-forge/issues/14#issuecomment-7869613308) · [#28](https://github.com/zexrox/vehicle-forge/issues/28)

### Emitter and surface editing with stored overrides (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Emitter assignments and explicit poses affect supported joints. Surface emission is separate from preview playback, optical estimates and game-controlled switching. · [docs/LIGHTING.md](../../docs/LIGHTING.md) · [docs/NATIVE_LIGHTING.md](../../docs/NATIVE_LIGHTING.md) · [studio/light_simulator.py](../../studio/light_simulator.py) · [`test_all_markers_and_suspend_single_override`](../../studio/test_emitter_panel.py) · [`test_edit_restore_and_reopen`](../../studio/test_lighting_panel.py) · [`test_live_native_pivot_aim_and_suspended_edits`](../../studio/test_light_simulator.py) · [`test_preview_assignment_is_separate_from_persistent_edit`](../../studio/test_light_simulator.py) · [`test_nested_signal_keeps_absolute_target_when_beam_turns`](../../tests/test_native_lighting.py) · [#14](https://github.com/zexrox/vehicle-forge/issues/14)

### Imported rear LED surfaces brighten and restore with braking

**In development** · Documented evidence. Recorded state was in development.

Native projection responds but imported dynamic material state is unresolved. · [docs/LIGHTING.md](../../docs/LIGHTING.md) · [#14](https://github.com/zexrox/vehicle-forge/issues/14)

### All native emissive states including reverse, hazards and indicators

**In development** · Documented evidence. Recorded state was in development.

Partial native states; full surface switching and transition coverage incomplete. · [docs/LIGHTING.md](../../docs/LIGHTING.md) · [#14](https://github.com/zexrox/vehicle-forge/issues/14)

### Independent low/high origins and DRL, fog, center stop and output disabling

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Generic emitters use per-LOD vertex colours and a single sRGB transfer. LMB night captures confirm the amber surface correction. Edited headlamp axes preserve the absolute pose of nested turn signals. Verified optional joints accept explicit positions. Aim, projected light shape and native switching require independent visual checks. · [docs/LIGHTING.md](../../docs/LIGHTING.md) · [compiler/lamp_pose.py](../../compiler/lamp_pose.py) · [docs/NATIVE_LIGHTING.md](../../docs/NATIVE_LIGHTING.md) · [compiler/complex_drawable.py](../../compiler/complex_drawable.py) · [compiler/native_materials.py](../../compiler/native_materials.py) · [`test_optional_plate_joint_requires_edit_and_keeps_mirror_off`](../../studio/test_light_simulator.py) · [`test_emission_mask_survives_non_lamp_parent`](../../tests/test_native_lighting.py) · [`test_native_emitter_and_body_output_at_each_lod`](../../tests/test_emission_colours.py) · [`test_selects_template_and_joint_within_current_level`](../../tests/test_emission_colours.py) · [#14](https://github.com/zexrox/vehicle-forge/issues/14)

### Shared source lamp colors, neutral LED regions and channel conversion

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

GLB and GTA V source color/channel and neutral DRL/reverse calibration regressions; Enhanced red tail strips observed, complete corrected state and brightness coverage pending. · [docs/LIGHTING.md](../../docs/LIGHTING.md) · [docs/GTA-V.md](../../docs/GTA-V.md) · [`test_source_light_color_strength_and_channel_survive_glb`](../../tests/test_gta5_import.py) · [`test_mixed_emission_atlas_qualifies_only_neutral_front_island`](../../tests/test_white_led.py) · [`test_dedicated_neutral_drl_and_reverse_variants`](../../tests/test_white_led.py) · [#12](https://github.com/zexrox/vehicle-forge/issues/12) · [#14](https://github.com/zexrox/vehicle-forge/issues/14)

### Suppress inherited native license plate assembly while preserving imported geometry

**Native gameplay validated** · Recorded evidence (no current test results). Recorded state was native gameplay validated.

Live assembly identified; staged selections excluded all plate variants for five add-ons and preserved 327 stock plate values. Maintainer confirmed Enhanced Urus spawns with unwanted plate absent. **Native scope** — Title 1.0.2.1 / VODKA 0.7.2; maintainer Enhanced Urus manual spawn and unwanted plate removal. Separate plate illumination and broader donor/LOD gameplay coverage pending. · [docs/LIGHTING.md](../../docs/LIGHTING.md) · [`test_only_addon_definition_plate_field_changes`](../../tests/test_plate_policy.py) · [`test_native_variants_discovered_from_shared_plate_group`](../../tests/test_plate_policy.py) · [#14](https://github.com/zexrox/vehicle-forge/issues/14)

## Vehicle animations

### Explicit door, hood and trunk mapping and hinge preflight (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Panel selection, ownership, hierarchy and hinge constraints; joint descriptor XYZ checked against local bind transforms, with per-panel donor deformation record ownership verified during glass remapping. · [docs/DEVIANT.md](../../docs/DEVIANT.md) · [`test_wrong_side_wrong_end_and_detached`](../../tests/test_panels.py) · [`test_stale_local_translation_with_consistent_inverse_bind`](../../tests/test_panel_preflight.py) · [`test_selected_panels_exclude_other_owners_and_refresh_each_lod`](../../tests/test_donor_deformation.py) · [#13](https://github.com/zexrox/vehicle-forge/issues/13)

### Native intact articulated panels on fitted vehicle

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Manually fitted Deviant native panel motion observed; post-impact hood limitation remains. **Native scope** — Authorized isolated Deviant fitted coupe test in donor documentation; observed intact panel motion. Runner/version for this particular observation not recorded there. · [docs/DEVIANT.md](../../docs/DEVIANT.md) · [#13](https://github.com/zexrox/vehicle-forge/issues/13)

### Universal automatic separate component recognition

**In development** · Documented evidence. Recorded state was in development.

Explicit selectors currently required for fitted panels. · [docs/DEVIANT.md](../../docs/DEVIANT.md) · [#13](https://github.com/zexrox/vehicle-forge/issues/13)

### Ordinary entry, exit and re-entry on reference vehicle

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Stationary exit and re-entry observed on Kiri; broader clearance validation separate. **Native scope** — Title 1.0.2.1 / VODKA 0.8.1 Kiri isolated session; stationary exit and re-entry. · [docs/RELEASE.md](../../docs/RELEASE.md) · [#13](https://github.com/zexrox/vehicle-forge/issues/13)

### Native intact articulation and entry clearance across donors and LODs

**In development** · Documented evidence. Recorded state was in development.

Broader validation and post-impact behavior incomplete. · [docs/DEVIANT.md](../../docs/DEVIANT.md) · [#13](https://github.com/zexrox/vehicle-forge/issues/13)

## Steering wheel animation

### Bind unique independent steering geometry across three LODs (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Structural tier validation with matching donor joint data. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [`test_steering_binding_uses_same_named_donor_joint_when_base_has_no_samples`](../../tests/test_donor_deformation.py) · [`test_semantic_steering_geometry_only_binds_unique_non_road_wheel`](../../tests/test_occupant_targets.py) · [#31](https://github.com/zexrox/vehicle-forge/issues/31)

### Native steering joint responds to driving input

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Kiri and Urus native motion observed; visual all-distance validation separate. **Native scope** — Native Kiri and Urus driving samples in occupant research; actual last-drawn steering joint followed input. Broad LOD visual checks excluded. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [#31](https://github.com/zexrox/vehicle-forge/issues/31)

### Editable wheel position and orientation serialized (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Native target readback and manual plane mapping verified; dynamic grip separate. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [`test_manual_steering_plane_normal_uses_inverse_transpose`](../../tests/test_occupant_targets.py) · [#31](https://github.com/zexrox/vehicle-forge/issues/31)

### Evaluate fixed-grip clip with measured runtime phase mapping (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

120 angle/phase observations; offline evaluation checks; not full IK. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [`test_runtime_state_evaluates_clip_phase_with_supplied_range`](../../tests/test_offline_passenger.py) · [#31](https://github.com/zexrox/vehicle-forge/issues/31)

### Confirm visible wheel motion at every active LOD and for combined geometry

**In development** · Documented evidence. Recorded state was in development.

Joint motion and structural binding do not prove broad visual parity. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [#31](https://github.com/zexrox/vehicle-forge/issues/31) · [#15](https://github.com/zexrox/vehicle-forge/issues/15)

## Seats and occupant positioning

### Native front seat translation follows source-space edit

**Native gameplay validated** · Recorded evidence (no current test results). Recorded state was native gameplay validated.

Driver and passenger displacement measured across Phoenix/Deviant. **Native scope** — Kiri Phoenix and Deviant sample measurements in occupant research, VODKA 0.8.1; documented requested vs actual passenger movement. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [`test_generic_rotated_parent_leaf_targets`](../../tests/test_occupant_targets.py) · [#30](https://github.com/zexrox/vehicle-forge/issues/30)

### Native driver/passenger reference poses with body scale and fingers (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Locally prepared reference data and separate captured pose display. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [`test_metadata_scale_preserves_root_and_scales_bone_lengths`](../../tests/test_offline_passenger.py) · [`test_native_passenger_reference_without_game`](../../studio/test_occupant_guides.py) · [#30](https://github.com/zexrox/vehicle-forge/issues/30)

### Read actual native joints and map to source coordinates

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Native samples with exact build provenance; stationary and moving occupants. **Native scope** — VODKA 0.8.1 isolated Kiri and Deviant and later Urus pose captures; exact matching compiled build and fit. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [#30](https://github.com/zexrox/vehicle-forge/issues/30)

### Editable native occupant yaw follows configured rotation

**In development** · Documented evidence. Recorded state was in development.

Leaf and mover trials failed to turn animated occupant; yaw preview-only. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [#30](https://github.com/zexrox/vehicle-forge/issues/30)

### Broader passenger layouts, seat counts and animation transitions

**In development** · Documented evidence. Recorded state was in development.

Two front seats validated on selected donors; other layouts remain open. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [#30](https://github.com/zexrox/vehicle-forge/issues/30)

## Inverse kinematics and hand placement

### Identify steering graph and measured phase contract

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Native graph observations validated normalization only. **Native scope** — Title 1.0.2.1 native trace, 120 angle/phase samples with measured range; actual IK and blend state excluded. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [#31](https://github.com/zexrox/vehicle-forge/issues/31)

### Reconstruct native blending, active IK constraints and evaluation order

**In development** · Documented evidence. Recorded state was in development.

Setter observations did not expose actual blend weights or active IK. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [#31](https://github.com/zexrox/vehicle-forge/issues/31)

### Exact dynamic hand contact and finger grip across wheels

**In development** · Documented evidence. Recorded state was in development.

Held-out wrist errors remain; no artificial compensation. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [#31](https://github.com/zexrox/vehicle-forge/issues/31)

### Predict actual native full-body pose offline within measured tolerance

**In development** · Documented evidence. Recorded state was in development.

Reference clip and captured poses differ from gameplay. · [research/OCCUPANT_POSITIONING.md](../../research/OCCUPANT_POSITIONING.md) · [#30](https://github.com/zexrox/vehicle-forge/issues/30) · [#31](https://github.com/zexrox/vehicle-forge/issues/31)

## Wheels and suspension

### Recognize and orient imported/shared/mirrored wheels (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Generic reflected and shared-instance regression. · [ROADMAP.md](../../ROADMAP.md) · [`test_parent_reflection_shared_mesh_and_independent_wheels`](../../tests/test_wheel_orientation.py) · [#15](https://github.com/zexrox/vehicle-forge/issues/15)

### Native four-rim visibility and basic driving for tested models

**Native gameplay validated** · Recorded evidence (no current test results). Recorded state was native gameplay validated.

After earlier overlap reports, the tester confirmed outer rims, brakes and rolling direction on both originals. The final group checks included donor and imported C63 wheels, imported Urus and Fortuner wheels. Earlier VODKA 0.7.2 checks covered four native-wheel fixtures. **Native scope** — Original VODKA 0.9.0 and LARP More Better 0.8.1 on title 1.0.2.1, Vehicle Forge 3a1a8327 with Vise Forge 0.9.10-forge.1 (runtime 71e2af12). Visual group confirmation. Full steering lock, suspension travel and LOD transitions remain separate checks. · [docs/RELEASE.md](../../docs/RELEASE.md) · [docs/ORIGINAL_RUNNERS.md](../../docs/ORIGINAL_RUNNERS.md) · [`test_native_socket_correction_is_idempotent`](../../tests/test_wheel_orientation.py) · [#15#issuecomment-7825782611](https://github.com/zexrox/vehicle-forge/issues/15#issuecomment-7825782611) · [#15#issuecomment-7910124887](https://github.com/zexrox/vehicle-forge/issues/15#issuecomment-7910124887)

### Verify road wheels forward/reverse and both steering locks across LODs

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Right-side roll and outer rim comparison confirmed on both originals. Physical joint experiments were withdrawn. Steering locks, suspension travel and transitions still need measured coverage. · [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) · [compiler/native_preflight.py](../../compiler/native_preflight.py) · [docs/ORIGINAL_RUNNERS.md](../../docs/ORIGINAL_RUNNERS.md) · [`test_spindle_and_steering_links`](../../tests/test_native_preflight.py) · [`test_valid_bind_cannot_mask_an_invalid_axle`](../../tests/test_native_preflight.py) · [#15](https://github.com/zexrox/vehicle-forge/issues/15)

### Verify suspension compression/rebound and travel

**In development** · Documented evidence. Recorded state was in development.

Ride-height mapping exists; obstacle travel unverified. · [ROADMAP.md](../../ROADMAP.md) · [#15](https://github.com/zexrox/vehicle-forge/issues/15)

### Bind tyre, rim, rotor and caliper components by owner and axle (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Separate rolling disc and stationary caliper owners, per-component fallback and fitted donor mounting records. Motion is assessed separately. · [tests/test_wheel_assembly.py](../../tests/test_wheel_assembly.py) · [tests/test_wheel_shader.py](../../tests/test_wheel_shader.py) · [docs/ORIGINAL_RUNNERS.md](../../docs/ORIGINAL_RUNNERS.md) · [compiler/wheel_kinematics.py](../../compiler/wheel_kinematics.py) · [`test_loose_hubs_and_nested_rotors_follow_separate_joints_in_every_tier`](../../tests/test_wheel_assembly.py) · [`test_shader_stride_matches_written_width_including_small_ids_in_wide_lod`](../../tests/test_wheel_shader.py) · [#15](https://github.com/zexrox/vehicle-forge/issues/15)

### Native disc rotation and stationary calipers through steering and travel

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Reported improvements cover some models only. Both axles, wheel modes and all tiers need confirmation. · [tests/test_wheel_kinematics.py](../../tests/test_wheel_kinematics.py) · [`test_native_tiers_and_imported_brake_owners`](../../tests/test_wheel_kinematics.py) · [#15](https://github.com/zexrox/vehicle-forge/issues/15)

## Handling and driving physics

### Independent vehicles drive on validated runner

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Reference spawn/entry/driving; stock IDs preserved. **Native scope** — Historical Kestrel VODKA 0.7.2 and Kiri VODKA 0.8.1 title 1.0.2.1 reference drives. · [docs/RELEASE.md](../../docs/RELEASE.md)

### Serialize independent handling record and five verified fields (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Separate keys and five mapped values; historical limited private driving comparisons. · [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) · [docs/RELEASE.md](../../docs/RELEASE.md) · [`test_separate_preset_bindings`](../../tests/test_handling_catalog.py)

### Repeatable comparative live handling measurements across imports

**In development** · Documented evidence. Recorded state was in development.

Broader measured runtime behavior and numeric readback unverified. · [docs/RELEASE.md](../../docs/RELEASE.md)

### Expanded drivetrain and handling parameter mapping

**Not implemented** · Documented evidence. Recorded state was not implemented.

Roadmap goal outside five fields. · [ROADMAP.md](../../ROADMAP.md)

## Collision geometry

### Compatible inherited collision enables reference driving

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Reference driving and contact baseline; no vehicle-specific collision fidelity claim. **Native scope** — Title 1.0.2.1 reference Kiri and Kestrel driving; no independent collision fit validation. · [docs/RELEASE.md](../../docs/RELEASE.md)

### Remove stale breakable-glass references at collision crash boundary

**Native gameplay validated** · Recorded evidence (no current test results). Recorded state was native gameplay validated.

PR #22 removed stale references; original Lancer reporter confirmed repeated collisions without crashes on VODKA 0.7.2. General collision and glass interaction are separate. **Native scope** — Original Mitsubishi Lancer reporter on VODKA 0.7.2; repeated collisions without crashes after PR #22, plus independent four-add-on test. · [ROADMAP.md](../../ROADMAP.md) · [`test_issue_20_stale_slot_reads_material_ids`](../../tests/test_vehicle_glass.py) · [#20#issuecomment-7850283666](https://github.com/zexrox/vehicle-forge/issues/20#issuecomment-7850283666) · [#22](https://github.com/zexrox/vehicle-forge/issues/22)

### Generate vehicle-specific collision shapes and validate clearance

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Read back intact composite children and the three inherited envelopes. Fitted source offsets are estimates. No custom collision shape or gameplay contact validation. · [compiler/collision_fit.py](../../compiler/collision_fit.py) · [compiler/native_preflight.py](../../compiler/native_preflight.py) · [studio/import_rules.py](../../studio/import_rules.py) · [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) · [`test_projected_box_and_signed_axes`](../../tests/test_collision_fit.py) · [`test_missing_children_or_corrupt_transform`](../../tests/test_collision_fit.py) · [`test_lod_disagreement_rejects_physics_changes_only`](../../tests/test_collision_fit.py) · [`test_clearance`](../../tests/test_collision_fit.py) · [`test_prepared_composites`](../../tests/test_collision_fit.py) · [#16](https://github.com/zexrox/vehicle-forge/issues/16)

### Repeated contact comparisons across sources/donors

**In development** · Documented evidence. Recorded state was in development.

Isolated native crashes remain unresolved/non-reproducible. · [docs/RELEASE.md](../../docs/RELEASE.md) · [docs/GTA-V.md](../../docs/GTA-V.md) · [#16](https://github.com/zexrox/vehicle-forge/issues/16) · [#25](https://github.com/zexrox/vehicle-forge/issues/25)

## Physical damage and deformation

### Vehicle-specific native damage zones and metadata

**Not implemented** · Documented evidence. Recorded state was not implemented.

Dedicated damage-system objectives remain open. · [ROADMAP.md](../../ROADMAP.md) · [#24](https://github.com/zexrox/vehicle-forge/issues/24)

### Body dents, deformation and bullet damage

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Compiler transfers owner records. Dents, projectile damage and repair still need native acceptance. · [ROADMAP.md](../../ROADMAP.md) · [`test_selected_panels_exclude_other_owners_and_refresh_each_lod`](../../tests/test_donor_deformation.py) · [#24](https://github.com/zexrox/vehicle-forge/issues/24)

### Damage-triggered component detachment and restoration

**Not implemented** · Documented evidence. Recorded state was not implemented.

Intact articulation is separate. · [ROADMAP.md](../../ROADMAP.md) · [#24](https://github.com/zexrox/vehicle-forge/issues/24)

### Native projectile contact, damage and glass breakage

**In development** · Documented evidence. Recorded state was in development.

Reference sanitation implemented; actual glass damage remains unresolved. · [ROADMAP.md](../../ROADMAP.md) · [#23](https://github.com/zexrox/vehicle-forge/issues/23)

### Complete repair and damaged LOD consistency

**Not implemented** · Documented evidence. Recorded state was not implemented.

Native repair acceptance outstanding. · [ROADMAP.md](../../ROADMAP.md) · [#24](https://github.com/zexrox/vehicle-forge/issues/24)

## Tuning and customization

### Configure supported vehicle paint/material properties (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Editor and classification support; broader native parity tracked under materials. · [docs/WORKSPACE.md](../../docs/WORKSPACE.md) · [`test_materials`](../../tests/test_import_rules.py)

### Native tuning and interchangeable upgrade parts

**Not implemented** · Documented evidence. Recorded state was not implemented.

Long-term goal. · [ROADMAP.md](../../ROADMAP.md)

### Custom native liveries and advanced paint options

**In development** · Recorded evidence (no current test results). Recorded state was in development.

The importer and compiler preserve supported printed surfaces and layers. Editing arbitrary native graphics and paint variants remains open. · [ROADMAP.md](../../ROADMAP.md) · [compiler/gta5_livery.py](../../compiler/gta5_livery.py) · [compiler/source_livery.py](../../compiler/source_livery.py) · [studio/livery_controls.py](../../studio/livery_controls.py) · [`test_linear_coverage_and_neutral_sponsor`](../../tests/test_source_livery.py)

### Vehicle-specific extras and special abilities

**Not implemented** · Documented evidence. Recorded state was not implemented.

Long-term goal. · [ROADMAP.md](../../ROADMAP.md)

### Working native dashboard instruments

**Not implemented** · Documented evidence. Recorded state was not implemented.

Roadmap goal; no validated custom instrument authoring. · [ROADMAP.md](../../ROADMAP.md)

## Custom vehicle audio

### Independent native engine audio authoring

**In development** · Documented evidence. Recorded state was in development.

Studio selects an independent native voice and offers parameter-based sound, preview and local reference audio. Full custom native audio authoring and broader in-game qualification remain open. · [ROADMAP.md](../../ROADMAP.md) · [docs/ENGINE_SOUND.md](../../docs/ENGINE_SOUND.md) · [engine_sound/design.py](../../engine_sound/design.py) · [engine_sound/references.py](../../engine_sound/references.py) · [#40](https://github.com/zexrox/vehicle-forge/issues/40)

### Map vehicle audio events and native playback

**Not implemented** · Documented evidence. Recorded state was not implemented.

No demonstrated custom audio pipeline. · [ROADMAP.md](../../ROADMAP.md)

## GTA V vehicle import

### Discover Legacy/Enhanced packages and nested DLCs (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

The built-in reader handles supported OPEN inputs. Tests cover incomplete containers, high variants across edition mismatches, distinct metadata, stream/data pairs and replacement isolation. · [docs/GTA-V.md](../../docs/GTA-V.md) · [studio/gta5_convert.py](../../studio/gta5_convert.py) · [docs/INTEGRATION.md](../../docs/INTEGRATION.md) · [`test_nested_dlc_and_editions`](../../tests/test_gta5_import.py) · [`test_equal_fragments_do_not_hide_distinct_package_metadata`](../../tests/test_gta5_import.py) · [`test_stream_sidecar_is_scoped_and_loose_replacement_cannot_borrow_a_dlc`](../../tests/test_gta5_import.py) · [`test_incomplete_containers_name_the_input_and_do_not_return_partial_results`](../../tests/test_gta5_import.py) · [`test_incomplete_or_other_edition_base_does_not_hide_readable_high`](../../tests/test_gta5_import.py) · [`test_import_publishes_only_a_complete_pair`](../../studio/test_source_integration.py) · [#12](https://github.com/zexrox/vehicle-forge/issues/12)

### Convert supported geometry, textures and associated resources (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Two Legacy and two Enhanced inputs converted locally. Geometry, texture and dictionary checks cover supported layouts. Missing external maps remain a separate limit. · [docs/GTA-V.md](../../docs/GTA-V.md) · [docs/INTEGRATION.md](../../docs/INTEGRATION.md) · [`test_serialized_glb`](../../tests/test_gta5_import.py) · [`test_sibling_packages_and_shared_dictionary`](../../tests/test_gta5_import.py) · [`test_both_editions_convert_without_external_programs`](../../tests/test_open_vehicle.py) · [`test_texture_channels_and_safe_names`](../../tests/test_open_vehicle.py) · [#12](https://github.com/zexrox/vehicle-forge/issues/12)

### Native independent add-on conversion on both tested editions

**In development** · Documented evidence. Recorded state was in development.

Clean Windows setup covered a Legacy import on VODKA and an Enhanced import on LMB. The native six-car sessions used existing packages. End-to-end gameplay for those freshly imported examples is a separate check. **Native scope** — VODKA 0.7.2 ABI-1, title 1.0.2.1; Legacy Urus, Enhanced Fortuner and follow-up Skyline registration/entry/driving. · [docs/GTA-V.md](../../docs/GTA-V.md) · [docs/ORIGINAL_RUNNERS.md](../../docs/ORIGINAL_RUNNERS.md) · [#12#issuecomment-7873312426](https://github.com/zexrox/vehicle-forge/issues/12#issuecomment-7873312426)

### Resolve broad external shared texture dependencies

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Projects record missing same-edition dictionaries, handling and ambiguous paint records. External resources and unsupported layouts can still limit conversion. · [docs/GTA-V.md](../../docs/GTA-V.md) · [studio/gta5_import.py](../../studio/gta5_import.py) · [studio/gta5_convert.py](../../studio/gta5_convert.py) · [`test_dependency_evidence_uses_only_declared_same_edition_inputs`](../../tests/test_gta5_import.py) · [`test_duplicate_variations_are_safe_but_conflicts_need_review`](../../tests/test_gta5_import.py) · [#12](https://github.com/zexrox/vehicle-forge/issues/12)

### Full native component, damage and collision conversion

**In development** · Documented evidence. Recorded state was in development.

Unsupported structures not copied blindly; remaining limitations documented. · [docs/GTA-V.md](../../docs/GTA-V.md) · [#12](https://github.com/zexrox/vehicle-forge/issues/12)

### Built-in GTA V conversion and offline reuse (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Built-in reader converts supported OPEN files offline without an external program. Bounds, dictionaries and texture channels are checked. Unsupported containers remain excluded. · [studio/gta5_reader.py](../../studio/gta5_reader.py) · [studio/gta5_records.py](../../studio/gta5_records.py) · [tools/reader_policy.py](../../tools/reader_policy.py) · [docs/GTA-V.md](../../docs/GTA-V.md) · [`test_both_editions_convert_without_external_programs`](../../tests/test_open_vehicle.py) · [`test_texture_channels_and_safe_names`](../../tests/test_open_vehicle.py) · [`test_disabled_reader_never_runs_or_downloads`](../../tests/test_player.py) · [#12](https://github.com/zexrox/vehicle-forge/issues/12)

## GLB/glTF import

### Read GLB and external glTF geometry and assets (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Equivalent geometry, local resource containment, stream lengths, material links and distinct node instances. · [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) · [docs/INTEGRATION.md](../../docs/INTEGRATION.md) · [`test_external_gltf_matches_glb`](../../tests/test_glb_geometry.py) · [`test_local_asset_uris`](../../studio/test_sources.py) · [`test_surface_contract_before_preview_or_build`](../../studio/test_source_integration.py) · [`test_mesh_instancing_is_valid_reused_node_is_not`](../../studio/test_source_integration.py)

### Normal editable projects with automatic configuration (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Studio imports reference vehicle and synthetic scenes. · [docs/WORKSPACE.md](../../docs/WORKSPACE.md) · [`test_reference_vehicle_import`](../../studio/test_sources.py) · [`test_import_routes`](../../studio/test_studio_workflows.py)

### Compile, install and drive GLB-based independent add-on

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Kiri and Kestrel reference gameplay. **Native scope** — Title 1.0.2.1 / VODKA 0.7.2 Kestrel and 0.8.1 Kiri reference workflow. · [docs/RELEASE.md](../../docs/RELEASE.md)

### Broad arbitrary model and component compatibility

**In development** · Documented evidence. Recorded state was in development.

Ambiguous/fused geometry and donor constraints still require correction. · [ROADMAP.md](../../ROADMAP.md) · [#13](https://github.com/zexrox/vehicle-forge/issues/13) · [#11](https://github.com/zexrox/vehicle-forge/issues/11)

## Existing vehicle editing and replacement

### Safely edit existing stock vehicle as a native replacement

**Not implemented** · Documented evidence. Recorded state was not implemented.

Independent add-ons are current supported workflow. · [ROADMAP.md](../../ROADMAP.md)

### Transactional replacement preserving stock recovery

**Not implemented** · Documented evidence. Recorded state was not implemented.

Future roadmap research. · [ROADMAP.md](../../ROADMAP.md)

## Donor vehicle compatibility

### Phoenix reference donor compile and native drive

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Reference Kiri/Kestrel with documented scope. **Native scope** — Title 1.0.2.1 / VODKA 0.7.2 and 0.8.1 reference Phoenix-based add-ons. · [docs/RELEASE.md](../../docs/RELEASE.md)

### Experimental Deviant donor selection and validation (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Donor selection, dependency and fitted panel tests. · [docs/DEVIANT.md](../../docs/DEVIANT.md) · [`test_import_save_reopen_and_cancel_switch`](../../studio/test_donor_selection.py) · [#17](https://github.com/zexrox/vehicle-forge/issues/17) · [#27](https://github.com/zexrox/vehicle-forge/issues/27)

### Mixed Phoenix/Deviant compilation and registration setup (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Mixed startup verified structurally; native combined acceptance remains incomplete. · [docs/DEVIANT.md](../../docs/DEVIANT.md) · [`test_deviant_review_checks_dependencies_before_install`](../../tests/test_package_preflight.py) · [#17](https://github.com/zexrox/vehicle-forge/issues/17)

### Complete native second-donor acceptance on integrated workflow

**In development** · Documented evidence. Recorded state was in development.

Contributor and local scoped native trials; combined acceptance still open. · [docs/DEVIANT.md](../../docs/DEVIANT.md) · [#17](https://github.com/zexrox/vehicle-forge/issues/17)

### More vehicle classes and donor profiles

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Layout-aware donor ranking and component catalog groups improve the road-vehicle shortlist. Compiler checks and native qualification remain separate. Special vehicle classes need dedicated evidence. · [ROADMAP.md](../../ROADMAP.md) · [studio/import_rules.py](../../studio/import_rules.py) · [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) · [docs/MIXED_DONORS.md](../../docs/MIXED_DONORS.md) · [compiler/donor_profiles.py](../../compiler/donor_profiles.py) · [docs/ORIGINAL_RUNNERS.md](../../docs/ORIGINAL_RUNNERS.md) · [research/component_catalog.py](../../research/component_catalog.py) · [docs/ALPHA_GUIDE.md](../../docs/ALPHA_GUIDE.md) · [`test_donor_comparison`](../../tests/test_import_rules.py) · [`test_hidden_handling_fields_preserve_explicit_mass`](../../studio/test_donor_selection.py) · [`test_fixed_layout_survives_reopen_and_rejects_mismatches`](../../studio/test_donor_selection.py) · [#29](https://github.com/zexrox/vehicle-forge/issues/29) · [#29#issuecomment-7919047234](https://github.com/zexrox/vehicle-forge/issues/29#issuecomment-7919047234) · [#36](https://github.com/zexrox/vehicle-forge/issues/36)

## Runner compatibility

### VODKA 0.7.2 gameplay on verified ABI-1 pairing

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Reference startup, spawn and driving. **Native scope** — Title 1.0.2.1 / VODKA 0.7.2 ABI-1 verified reference. · [docs/RUNNER_PROFILES.md](../../docs/RUNNER_PROFILES.md)

### VODKA 0.8.1 gameplay on verified ABI-1 pairing

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Reference startup, spawn, drive and restart. **Native scope** — Title 1.0.2.1 / VODKA 0.8.1 ABI-1 isolated Kiri and compact game environment. · [docs/RUNNER_PROFILES.md](../../docs/RUNNER_PROFILES.md) · [docs/RELEASE.md](../../docs/RELEASE.md)

### Detect versions and check local installation requirements (offline)

**Implemented** · Recorded evidence (no current test results). Recorded state was implemented.

Local folder and launcher evidence is separate from fingerprint, runtime and startup verification. Changed installations are rechecked. · [docs/RUNNER_PROFILES.md](../../docs/RUNNER_PROFILES.md) · [`test_known_then_changed_runtime_and_updated_profile`](../../tests/test_runner_discovery.py) · [`test_bin_update_never_uses_verified_backup`](../../tests/test_runner_discovery.py) · [`test_new_release_families_require_independent_startup_approval`](../../tests/test_runner_architecture.py) · [`test_raw_build_and_staged_fork_have_different_trust`](../../tests/test_runner_selection.py) · [`test_external_runtime_is_checked_without_writing`](../../tests/test_runner_dependencies.py) · [#7](https://github.com/zexrox/vehicle-forge/issues/7) · [#19](https://github.com/zexrox/vehicle-forge/issues/19)

### Complete native gameplay across 0.7.3–0.8.0

**In development** · Documented evidence. Recorded state was in development.

0.7.7 and 0.8.0 registration only; others Cargo checks/experimental. · [docs/RUNNER_PROFILES.md](../../docs/RUNNER_PROFILES.md)

### Native PascalVODKA and LARP City validation

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Experimental. Local 0.9.10 pair recognized. Newer Pascal layouts use synthetic fixtures. Original automatic preparation and gameplay remain unverified. · [docs/RUNNER_PROFILES.md](../../docs/RUNNER_PROFILES.md) · [vehicle_runtime/runner_identity.py](../../vehicle_runtime/runner_identity.py) · [`test_pascal_launchers_and_unlisted_updates_are_not_trust`](../../tests/test_runner_discovery.py) · [`test_pascal_picker_update_and_diagnostics`](../../studio/test_setup_storage.py)

### Play installed add-ons across supported launchers and Windows restarts

**Native gameplay validated** · Recorded evidence (no current test results). Recorded state was native gameplay validated.

Earlier adapted VODKA and separate LMB launcher profiles passed linked Play. New original profiles support an independent shortcut. Creation, target verification and live-setting checks passed locally. Gameplay via the shortcut remains pending. **Native scope** — Windows x64, title 1.0.2.1. LMB 0.8.1 Play confirmed after reboot and a helper update. Unchanged full reboot test on VODKA 0.9.0 with Vise Forge, original portable launcher and Studio closed. Kiri Update, Urus and Deviant spawned, entered, driven and exited. · [docs/RUNNER_PROFILES.md](../../docs/RUNNER_PROFILES.md) · [docs/PERSISTENT_PLAY.md](../../docs/PERSISTENT_PLAY.md) · [docs/ORIGINAL_RUNNERS.md](../../docs/ORIGINAL_RUNNERS.md) · [vehicle_runtime/launcher_link.py](../../vehicle_runtime/launcher_link.py) · [`test_live_launcher_arguments_are_profile_bound`](../../tests/test_launcher_link.py) · [`test_persistent_play_revalidates_current_profile_and_title`](../../tests/test_launcher_link.py) · [`test_lmb_profile_is_separate_pinned_and_repeatable`](../../tests/test_launcher_link.py) · [`test_external_play_does_not_treat_missing_package_as_uninstall`](../../tests/test_launch_prepared.py) · [`test_upstream_requires_complete_reviewed_bundle`](../../tests/test_launcher_link.py) · [`test_shortcut_rechecks_profile_and_reloads_live_settings`](../../tests/test_launcher_link.py) · [`test_managed_shortcuts_verified_by_windows_without_reconfiguring_play`](../../tests/test_launcher_link.py) · [#7](https://github.com/zexrox/vehicle-forge/issues/7) · [#19](https://github.com/zexrox/vehicle-forge/issues/19)

### Compatible additional title builds and future runner revisions

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Title 1.0.2.1 only. Darner 2026.12.26.01 reached native registration with six additions. Release verification and transactional updates are checked separately from gameplay. · [docs/RUNNER_PROFILES.md](../../docs/RUNNER_PROFILES.md) · [`test_two_releases_are_detected_without_inheriting_the_title_or_pair`](../../tests/test_runner_capabilities.py) · [`test_darner_origin_by_size_and_published_hash_without_activation`](../../tests/test_runner_release.py) · [`test_darner_native_layer_reused_by_newer_compatible_release`](../../tests/test_runner_update.py) · [`test_rollback_after_reauthorization_or_catalog_failure`](../../tests/test_runner_update.py)

### Reject mixed files and prepare the six-file player inventory (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Verified all six original files after automatic setup on clean Windows with an adapted VODKA 0.9.0 host. Local dependency failures block activation before consent. Separate tests cover optional diagnostics, offline reuse and rollback. · [vehicle_runtime/player.py](../../vehicle_runtime/player.py) · [docs/RUNNER_PROFILES.md](../../docs/RUNNER_PROFILES.md) · [studio/runner_status.py](../../studio/runner_status.py) · [studio/runner_setup.py](../../studio/runner_setup.py) · [`test_player_no_compiler_no_diagnostics_and_offline_reuse`](../../tests/test_player.py) · [`test_rollback_consent_and_no_overwrite`](../../tests/test_player.py) · [`test_diagnostics_need_distinct_approval`](../../tests/test_player.py) · [`test_pending_player_is_distinct_from_stock_and_does_not_skip_consent`](../../studio/test_runner_setup.py) · [`test_local_runtime_failure_precedes_player_consent_and_download`](../../studio/test_runner_setup.py) · [#7](https://github.com/zexrox/vehicle-forge/issues/7) · [#19](https://github.com/zexrox/vehicle-forge/issues/19) · [#38](https://github.com/zexrox/vehicle-forge/issues/38)

### Spawn with original VISE 0.9.7 on adapted LMB without diagnostics

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

Entering reported in logs. The 330 model checks and 22 snapshots belong to a separate developer session. **Native scope** — User-confirmed spawning on the earlier adapted LMB 0.8.1 profile. Launch method, driving, exit, fresh install and restart unknown. · [docs/PERSISTENT_PLAY.md](../../docs/PERSISTENT_PLAY.md)

### Gameplay on adapted VODKA 0.9.0 without diagnostics

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

An earlier six-file test on the adapted player confirmed spawning, entering, driving and exiting four configurations. **Native scope** — Physical Windows, title 1.0.2.1, adapted VODKA 0.9.0 through Studio with unmodified VISE 0.9.7 and no diagnostic plugin. Separate from original-runner acceptance. · [docs/PERSISTENT_PLAY.md](../../docs/PERSISTENT_PLAY.md) · [docs/RUNNER_PROFILES.md](../../docs/RUNNER_PROFILES.md)

### Launch public source ZIP add-ons from original VODKA and LMB folders

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Direct catalogues and managed archives coexist. Studio inspects host structure, origin and Direct3D dependencies. Experimental families and untested updates require further gameplay checks. · [docs/RUNNER_CONTRACT.md](../../docs/RUNNER_CONTRACT.md) · [tools/check_runner_readiness.py](../../tools/check_runner_readiness.py) · [vehicle_runtime/player_component.py](../../vehicle_runtime/player_component.py) · [tools/build_player_component.py](../../tools/build_player_component.py) · [vehicle_runtime/source_player.py](../../vehicle_runtime/source_player.py) · [tools/runner_adapter.py](../../tools/runner_adapter.py) · [vehicle_runtime/managed_player.py](../../vehicle_runtime/managed_player.py) · [docs/ORIGINAL_RUNNERS.md](../../docs/ORIGINAL_RUNNERS.md) · [vehicle_runtime/stock_player.py](../../vehicle_runtime/stock_player.py) · [vehicle_runtime/stock_vfs.py](../../vehicle_runtime/stock_vfs.py) · [vehicle_runtime/shared_game.py](../../vehicle_runtime/shared_game.py) · [docs/RESOURCES.md](../../docs/RESOURCES.md) · [vehicle_runtime/layered_startup.py](../../vehicle_runtime/layered_startup.py) · [studio/runner_setup.py](../../studio/runner_setup.py) · [vehicle_runtime/stock-runtime.json](../../vehicle_runtime/stock-runtime.json) · [docs/RUNNER_PROFILES.md](../../docs/RUNNER_PROFILES.md) · [vehicle_runtime/catalogue.py](../../vehicle_runtime/catalogue.py) · [README.md](../../README.md) · [`test_public_stock_never_installs_without_source_consent`](../../tests/test_managed_player.py) · [`test_source_compilation_and_approval_are_independent`](../../tests/test_managed_player.py) · [`test_source_rejects_modified_and_unsafe_input_before_tools`](../../tests/test_managed_player.py) · [`test_evidence_requires_actual_archive_selection_and_matching_owner`](../../tests/test_managed_player.py) · [`test_unavailable_source_cannot_install_tools_or_approve_stock`](../../tests/test_managed_player.py) · [`test_source_build_checks_workspace_before_caching_or_installing`](../../tests/test_managed_player.py) · [`test_interactive_microsoft_setup_uses_compatible_flags`](../../tests/test_managed_player.py) · [`test_developer_build_offers_preparation_but_keeps_abi_zero`](../../studio/test_runner_setup.py) · [`test_precompiled_choice_uses_one_pairing_prompt_and_no_build`](../../studio/test_runner_setup.py) · [`test_precompiled_choice_never_builds_or_mutates_either_original`](../../tests/test_managed_player.py) · [`test_remote_requires_corresponding_source_and_reuses_cache`](../../tests/test_managed_player.py) · [`test_component_damage_or_interrupted_publication_never_activates`](../../tests/test_managed_player.py) · [`test_public_preflight_ignores_the_local_archive_and_authorizations`](../../tests/test_managed_player.py) · [`test_player_moves_without_authorization_or_stale_session`](../../tests/test_managed_player.py) · [`test_source_zip_shows_offline_action_for_original_without_startup_support`](../../studio/test_runner_setup.py) · [`test_original_vfs_separate_consent_and_no_abi_or_source_build`](../../tests/test_managed_player.py) · [`test_original_vfs_rejects_different_scope_and_local_runtime_change`](../../tests/test_managed_player.py) · [`test_original_profile_links_have_no_unguarded_lifetime`](../../tests/test_game_environment.py) · [`test_original_profile_supervisor_removes_links_after_child_exit`](../../tests/test_game_environment.py) · [`test_recover_indexed_stock_requires_unchanged_sources_and_digest`](../../studio/test_game_resources.py) · [`test_picker_zip_verifies_only_startup_data_and_rejects_bad_export`](../../studio/test_game_resources.py) · [`test_isolated_original_profiles_and_no_cross_approval`](../../tests/test_layered_player.py) · [`test_canonical_patch_required_even_when_digest_updated`](../../tests/test_layered_vfs.py) · [`test_replacement_rollback_and_uninstall`](../../tests/test_layered_vfs.py) · [`test_separate_profiles_keep_fixed_pairings_and_offer_escape_from_missing_xml`](../../studio/test_layered_setup.py) · [`test_switch_restores_xml_gate_and_keeps_all_stock_checks`](../../studio/test_layered_setup.py) · [`test_original_inventory_ignores_only_unstaged_files_and_never_uses_abi1`](../../tests/test_layered_player.py) · [`test_missing_original_file_can_retry_without_offline_or_legacy_loop`](../../studio/test_runner_setup.py) · [`test_incomplete_appdata_bin_fails_closed_before_setup_and_allows_repair`](../../tests/test_layered_player.py) · [#7](https://github.com/zexrox/vehicle-forge/issues/7) · [#19](https://github.com/zexrox/vehicle-forge/issues/19) · [#38](https://github.com/zexrox/vehicle-forge/issues/38)

## Studio functionality and usability

### Textured preview, UVs and material display controls (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Three selection styles share GPU geometry. Orbit, zoom, focus loss and sun gestures cancel picks. The linear-light viewport compares original and edited materials in selectable environments with a separate lamp simulator. · [docs/WORKSPACE.md](../../docs/WORKSPACE.md) · [docs/INTEGRATION.md](../../docs/INTEGRATION.md) · [studio/preview_world.py](../../studio/preview_world.py) · [studio/selection_overlay.py](../../studio/selection_overlay.py) · [docs/MATERIAL_PREVIEW.md](../../docs/MATERIAL_PREVIEW.md) · [`test_normalized_interleaved_secondary_uv_and_transform`](../../studio/test_preview_renderer.py) · [`test_invalidate_only_affected_texture_variants`](../../studio/test_preview_renderer.py) · [`test_fitted_tiers_keep_disconnected_trim_and_node_keys`](../../studio/test_preview_renderer.py) · [`test_fitted_wheel_uses_original_selector_after_guide_filter`](../../studio/test_preview_renderer.py) · [`test_returning_drag_wheel_and_lost_motion`](../../studio/test_navigation.py) · [`test_lighting_surface_picks_are_deferred`](../../studio/test_navigation.py) · [`test_global_preference_survives_reload_and_invalid_value_defaults`](../../studio/test_selection_style.py) · [`test_projection_temperature_wetness_and_animation`](../../studio/test_lighting_gl.py)

### Workspace/library persistence, relocation and recovery (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Move, keep, reopen, explicit previous-copy review, path rebasing, safe empty-folder removal and disconnected-drive protection. · [docs/WORKSPACE.md](../../docs/WORKSPACE.md) · [`test_reported_layout_empty_trees_metadata_and_restart`](../../tests/test_workspace_cleanup.py) · [`test_repair_after_old_migration_does_not_require_moving_again`](../../tests/test_workspace_cleanup.py) · [`test_import_build_install_then_move_and_reuse`](../../tests/test_workspace_cleanup.py) · [`test_nested_move_manual_relocation_and_reopen`](../../tests/test_workspace_storage.py) · [`test_failure_retains_source`](../../tests/test_workspace_storage.py)

### Check the selected folder and activate a compatible saved profile (offline)

**Implemented** · Recorded evidence (no current test results). Recorded state was implemented.

Local folder, exact host checks, inline resource permission and separate environment preparation. · [docs/QUICK_START.md](../../docs/QUICK_START.md) · [`test_missing_runner_never_offers_download_or_build`](../../studio/test_runner_setup.py) · [`test_finish_activates_without_launch`](../../studio/test_runner_setup.py) · [#1](https://github.com/zexrox/vehicle-forge/issues/1) · [#2](https://github.com/zexrox/vehicle-forge/issues/2) · [#9](https://github.com/zexrox/vehicle-forge/issues/9)

### Launch selected verified runner with safe pending preparation (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Prerequisite and duplicate-launch checks; matching launcher storage is reused, existing save conflicts are blocked and a managed startup provider is verified before launch. A local VODKA 0.7.2 launch registered an installed add-on and used the existing launcher settings; the user confirmed saves and display settings. A repeated Studio launch reached zero pending pipelines, loaded the existing renderer library and retained the savegames; the private cache file counts were unchanged. · [docs/WORKSPACE.md](../../docs/WORKSPACE.md) · [docs/QUICK_START.md](../../docs/QUICK_START.md) · [`test_stage_only_when_pending_and_reject_running`](../../tests/test_launch_prepared.py) · [`test_matching_launcher_uses_one_save_and_cache_directory`](../../tests/test_runner_storage.py) · [`test_preserve_old_private_save_and_reject_divergence`](../../tests/test_runner_storage.py) · [`test_unmanaged_provider_and_interrupted_swap_preserved`](../../tests/test_runner_storage.py)

### Editable vehicle library, identity, materials and anchor controls (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Shared surface assignments, material copies, palette selection, maps, restore and saved edits. Studio reads the shader used by a verified build for each tier. · [docs/WORKSPACE.md](../../docs/WORKSPACE.md) · [studio/material_editor.py](../../studio/material_editor.py) · [docs/NATIVE_MATERIALS.md](../../docs/NATIVE_MATERIALS.md) · [`test_editor_and_library`](../../studio/test_studio_workflows.py) · [`test_move_mirror_history_and_seat_restore`](../../studio/test_emitter_panel.py) · [`test_compiled_report_uses_actual_lod_binding_and_build_receipt`](../../studio/test_material_editor.py) · [`test_texture_replacement_channel_inspection_uv_removal_restore`](../../studio/test_material_editor.py)

### Advanced interior/collision editor and richer import formats (offline)

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Indexed OBJ triangles with per-corner normals and UVs use the editable GLB path. Unsupported material directives and invalid faces stop import. The broader editor and other formats remain open. · [ROADMAP.md](../../ROADMAP.md) · [studio/obj_geometry.py](../../studio/obj_geometry.py) · [studio/scene_output.py](../../studio/scene_output.py) · [docs/QUICK_START.md](../../docs/QUICK_START.md) · [`test_obj_import_preserves_seams_indices_and_editable_glb`](../../studio/test_desktop_ux.py) · [`test_invalid_obj_does_not_create_project_or_follow_material_paths`](../../studio/test_desktop_ux.py) · [#10](https://github.com/zexrox/vehicle-forge/issues/10)

### Library sidebar drop and editable single-model import (offline)

**Implemented** · Documented evidence. Recorded state was implemented.

Library, example and editor captured on Windows. System reports the included vehicle reader. · [studio/studio_library.py](../../studio/studio_library.py) · [docs/QUICK_START.md](../../docs/QUICK_START.md)

### Separate editor repair from optional builds (offline)

**Implemented** · Documented evidence. Recorded state was implemented.

System checks the interpreter and locked libraries. Optional tools do not count by default. · [studio/system_page.py](../../studio/system_page.py) · [tools/bootstrap.py](../../tools/bootstrap.py) · [#2](https://github.com/zexrox/vehicle-forge/issues/2)

### Start from a fresh source extraction without installed tools (offline)

**Implemented** · Recorded evidence (no current test results). Recorded state was implemented.

Two clean Windows 11 guests started Studio from the source ZIP without developer tools. Both kept the selected profile and package after offline restart. The player archive came from a local folder. Public delivery is tracked separately. · [tools/bootstrap.py](../../tools/bootstrap.py) · [docs/GETTING_STARTED.md](../../docs/GETTING_STARTED.md) · [docs/WINDOWS_ENTRY.md](../../docs/WINDOWS_ENTRY.md) · [docs/ORIGINAL_RUNNERS.md](../../docs/ORIGINAL_RUNNERS.md) · [`test_exact_starter_and_inputs`](../../tests/test_windows_entry.py) · [`test_starter_uses_own_directory_and_rejects_arbitrary_arguments`](../../tests/test_windows_entry.py) · [#1](https://github.com/zexrox/vehicle-forge/issues/1) · [#9](https://github.com/zexrox/vehicle-forge/issues/9)

### Build and reuse an encoder keyed by source and target (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Source and Windows x64 target pins verified. Tests cover offline reuse, repair, tampered sources and binary substitution. Optional developer builds are separate. · [tools/setup_sources.py](../../tools/setup_sources.py) · [docs/BUILD.md](../../docs/BUILD.md) · [compiler/prebuilt/NOTICES.md](../../compiler/prebuilt/NOTICES.md) · [`test_auto_setup_then_offline_reuse_and_repair`](../../tests/test_source_encoder.py) · [`test_reject_modified_distribution_before_execution`](../../tests/test_source_encoder.py) · [`test_source_pin_survives_git_archive_line_endings`](../../tests/test_source_encoder.py) · [#2](https://github.com/zexrox/vehicle-forge/issues/2)

## Package management and installation

### Compile/install/remove with visible package and session state (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Seven mixed-profile local packages, replacements, four removal and reinstallation cycles and a consistent index. Preflight protects unrelated files even when added after review. Direct updates and removals verify ownership. · [docs/WORKSPACE.md](../../docs/WORKSPACE.md) · [docs/INTEGRATION.md](../../docs/INTEGRATION.md) · [`test_transactions_and_same_version_update`](../../tests/test_package_status.py) · [`test_resource_collision`](../../tests/test_package_preflight.py) · [`test_first_install_on_fresh_runner_creates_library_only_after_approval`](../../tests/test_package_preflight.py) · [`test_missing_previous_library_cannot_be_treated_as_fresh`](../../tests/test_package_preflight.py) · [`test_foreign_file_added_after_review_protected_for_update_and_removal`](../../tests/test_package_preflight.py) · [`test_untracked_folder_cannot_be_claimed_by_model_id`](../../tests/test_package_preflight.py) · [`test_locked_cleanup_never_offers_a_partial_rollback`](../../tests/test_package_preflight.py) · [#3](https://github.com/zexrox/vehicle-forge/issues/3) · [#4](https://github.com/zexrox/vehicle-forge/issues/4)

### Native startup installs independent add-on resources

**Native gameplay validated** · Documented evidence. Recorded state was native gameplay validated.

The native device reader applied 19 changes without a manual XML export. Each session mounted private handling data and registered 30 streams. Earlier Kiri and Kestrel checks used the adapted startup path. **Native scope** — Original VODKA 0.9.0 and LARP More Better 0.8.1 on title 1.0.2.1, Vehicle Forge 3a1a8327 with Vise Forge 0.9.10-forge.1 (runtime 71e2af12). Verified standard executables, ABI 0 with the local six-component archive. · [docs/RELEASE.md](../../docs/RELEASE.md) · [docs/ORIGINAL_RUNNERS.md](../../docs/ORIGINAL_RUNNERS.md)

### Startup staging rollback after provider/archive/config interruption (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Provider moves and profile replacement are covered by interruption tests. Damaged compression entries are rebuilt and verified before replacement. · [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) · [docs/INTEGRATION.md](../../docs/INTEGRATION.md) · [`test_interrupt_after_provider_moves`](../../tests/test_staging.py) · [`test_interrupt_after_profile_replace`](../../tests/test_staging.py) · [`test_damaged_startup_cache_recovers_atomically_and_reuses_verified_data`](../../tests/test_package_preflight.py) · [#6](https://github.com/zexrox/vehicle-forge/issues/6) · [#26](https://github.com/zexrox/vehicle-forge/issues/26)

### Compact isolated environment without full game duplication or hardlinks (offline)

**Automated test validated** · Recorded evidence (no current test results). Recorded state was automated test validated.

Legacy adapted overlay uses a private archive without hardlinks. The original-runner path instead requires same-volume links behind a read guard. · [docs/RUNNER_PROFILES.md](../../docs/RUNNER_PROFILES.md) · [docs/ORIGINAL_RUNNERS.md](../../docs/ORIGINAL_RUNNERS.md) · [`test_overlay_copies_only_archive_without_hardlinks`](../../tests/test_game_environment.py)

### Large add-on libraries and resource allocation recovery (offline)

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Seven real packages staged locally. Synthetic mixed-donor metadata fit 18 entries and exceeded a fixed pool at 67. Compressed size is a separate constraint. On-demand registration remains open. · [ROADMAP.md](../../ROADMAP.md) · [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) · [vehicle_runtime/startup.py](../../vehicle_runtime/startup.py) · [vehicle_runtime/package_preflight.py](../../vehicle_runtime/package_preflight.py) · [docs/WORKSPACE.md](../../docs/WORKSPACE.md) · [docs/INTEGRATION.md](../../docs/INTEGRATION.md) · [`test_capacity_is_measured_for_replacement_without_copying_meshes`](../../tests/test_package_preflight.py) · [#25](https://github.com/zexrox/vehicle-forge/issues/25)

### Player-only add-on install and rollback without SDK (offline)

**In development** · Recorded evidence (no current test results). Recorded state was in development.

Studio offers reviewed recovery of an intact previous package after interruption, even without an existing history folder. A separate install-only workflow without the SDK remains unverified. Package operations work without Studio imports in isolated tests. This does not establish a separate supported player distribution. · [ROADMAP.md](../../ROADMAP.md) · [docs/WORKSPACE.md](../../docs/WORKSPACE.md) · [vehicle_runtime/studio_history.py](../../vehicle_runtime/studio_history.py) · [vehicle_runtime/library.py](../../vehicle_runtime/library.py) · [vehicle_runtime/core.py](../../vehicle_runtime/core.py) · [`test_reinstall_keeps_project_only_for_identical_profile_and_revision`](../../tests/test_studio_history.py) · [`test_restore_after_replacement_preserves_current_even_when_index_write_fails`](../../tests/test_package_preflight.py) · [`test_restore_interrupted_between_renames_requires_its_own_review`](../../tests/test_package_preflight.py) · [`test_interrupted_restore_rejects_foreign_files_and_changes_since_review`](../../tests/test_package_preflight.py) · [`test_restore_menu_keeps_interrupted_selection_and_requires_review`](../../studio/test_desktop_ux.py) · [`test_runtime_installs_and_removes_without_studio`](../../tests/test_runtime_core.py) · [#18](https://github.com/zexrox/vehicle-forge/issues/18) · [#39](https://github.com/zexrox/vehicle-forge/issues/39)

### Verify the source ZIP, Windows starter and Rust texture encoder (offline)

**Implemented** · Documented evidence. Recorded state was implemented.

The source ZIP permits two approved project binaries with exact SHA-256 pins, corresponding sources, build instructions and notices. Vise Forge is a separate download. · [tools/check_bundle.py](../../tools/check_bundle.py) · [tools/encoder_release.py](../../tools/encoder_release.py) · [tests/test_source_encoder.py](../../tests/test_source_encoder.py) · [docs/RELEASE.md](../../docs/RELEASE.md) · [docs/DISTRIBUTION.md](../../docs/DISTRIBUTION.md)

### Distribution and end-user update availability (offline)

**In development** · Documented evidence. Recorded state was in development.

The source preview is public. The Windows alpha has signed file and update manifests. Public download, production updater and new runtime checks follow the corresponding releases. · [docs/RELEASE.md](../../docs/RELEASE.md) · [docs/DISTRIBUTION.md](../../docs/DISTRIBUTION.md) · [vehicle_runtime/app_release.py](../../vehicle_runtime/app_release.py) · [docs/STUDIO_UPDATES.md](../../docs/STUDIO_UPDATES.md)
