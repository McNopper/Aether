# Release notes — Aether

Notes of each Aether release, newest first. A short history of all releases is in
[PLAN.md](PLAN.md#release-history); older details are in `git log`.

## Aether v1.3.0-pre-alpha (2026-12-28) — prerelease

Minor prerelease with the `v1.3.0-pre-alpha` family (`project` version `1.3.0`). Aether library
behavior is unchanged from `v1.2.3-pre-alpha`; this minor family release carries Harmonia's
GPU memory-footprint reductions and non-crash budget management, and Aether ships documentation
consolidation, removal of the local pier-city test overlay from the repository, and two
additional tracked CLI tests. `slang_math` stays pinned to `v1.0.0-pre-alpha`.

## Changes

- Removed the local-only pier-city stress-test files from the repository working tree to
  `C:\Temp\Pathtracing\external_aether_overlays\pier_city_20261227` (776 files, SHA-256 verified
  byte-identical before and after the move). Cleared `skip-worktree` on `tests/CMakeLists.txt`
  and removed all pier-city lines from `.git/info/exclude`. Tracked CMake files never reference
  pier-city sources.
- Added two general `aether-validate` command-line tests (`test_validate_counts_lights` and
  `test_validate_rejects_light_unit_mismatch`) to tracked `tests/CMakeLists.txt` using tracked
  fixtures `tests/fixtures/lights.scene.toml` and `tests/fixtures/lights_rejected.scene.toml`.
- Documentation consolidation (commit `f82cd56` plus test-count corrections): deduplicated
  `AGENTS.md` against `README.md` with verified anchors, corrected `map_*` slot count (18) and
  separate vector inputs, canonical path precedence, colorspace `lin_ap1_scene`, and clean-tree
  test counts. Fixed a broken 2/3-column `What is not done` table and removed stale completed
  rows from `PLAN.md`.

## Verification

- Clean local Windows `ctest` (no `skip-worktree` overlays): **217/217 passed, 0 failed, 0 skipped**
  (18.91 s; `test_tidy` and `test_arch` enabled); local WSL Linux `ctest`: 100% tests passed, 0 tests failed out of 216
  with `test_tidy` skipped by its exit-77 contract (`vswhere` clang-tidy lookup).
- Hosted CI shape note: CI registers `test_tidy` only for `analysis` (216 tests); v1.2.3 hosted CI
  before adding the 2 CLI tests measured 214/214 on Windows and `213` executed + `test_tidy` skip
  on Linux. Prior v1.2.3 `227` local figure included the now-removed local pier-city overlay.
- WSL Linux CI legs: All four repos verified on WSL Linux from clean index exports on CI Vulkan SDK `1.4.370.0` (Slang `2026.23.1`): Harmonia (build `rc=0` with 0 non-minizip warnings, `cppcheck` CI errors/warnings `0`/`0`, `ruff` CI exit `0`); Hyperion (build `rc=0` with 0 non-minizip warnings, `cppcheck` CI errors/warnings `0`/`0`, `ruff` CI exit `0`); Theia (build `rc=0` with 0 non-minizip warnings, `cppcheck` CI errors/warnings `0`/`0`, `ruff` CI exit `0`); Aether (clean build (0 warnings), `cppcheck` CI errors/warnings `0`/`0`, `ruff` CI exit `0`, `ctest` 100% tests passed, 0 tests failed out of 216 (0.8s) (`test_tidy` skipped per exit-77 contract)).
- Static/lint: `format-check`/`clang-format` 22.1.3 CI-exact on src, include and tests, CMake
  `cppcheck` target, clean-export `ruff` and `bandit`, `actionlint`, `yamllint -d relaxed` on LF
  copies, `docs-refs --strict` (0 findings, 0 warnings) — all pass.
- GitHub Release for this tag is published as a prerelease only after hosted `Build` CI passes
  on both `windows-latest` and `ubuntu-26.04` on the exact release commit.

## Aether v1.2.3-pre-alpha (2026-12-26) — prerelease

Prerelease releasing the three animation, material-metadata and opacity-micromap commits
that landed on `main` after v1.2.2-pre-alpha, together with the `v1.2.3-pre-alpha` family.
slang-math stays pinned to tag `v1.0.0-pre-alpha`.

## Changes

- Animation per-track extrapolation (`aed74d4`): `AnimationTrack` gains `Extrapolation`
  (`Clamp`, `Loop`, `PingPong`) with TOML key `extrapolation` (default `clamp`, existing
  scenes unchanged); loop wraps `[first, last)`, ping-pong folds over `2*span` turning at the
  last key, independent of interpolation; strict token validation; single-key tracks stay
  constant.
- Material-library `[meta]` metadata and per-material descriptions (`69a98cd`): optional
  `[meta]` table (schema, version, model, title, description, generator) exposed via
  `MaterialLibrary::meta()` and never loaded as a material; `MaterialDesc::description` and
  scene link summary `material_descriptions` into `LinkMeta::materialDescriptions`; Python
  consumers skip `[meta]` and accept `description` in lockstep.
- Blender opacity micromap export (`660e9d1`): opt-in `bake_opacity_micromaps` (default off,
  default exports bit-identical) exports OBJ material groups, bakes groups with resolved
  `map_geometry_opacity` via `tools/omm_bake.py` and writes `opacity_micromaps` into
  `[[mesh]]`; `render_micromap_toml` gains `rel_base` for `--check` path resolution;
  non-decodable opacity sources skip with a reported warning.

## Verification (2026-12-26)

- Windows full `ctest --test-dir build --output-on-failure`: **227/227 passed, 0 failed,
  0 skipped** (exit 0, 28.34 s, includes `test_tidy` and analysis checks).
- Linux WSL2 Ubuntu (`g++ 15.2.0`, exact CI Linux configure flags, `-Wall -Wextra -Werror`):
  clean configure and full build **PASS** (59/59 Ninja steps, **0 warnings**); Linux serial
  `ctest` **226/226 executed tests passed, 0 failed** (`test_tidy` skipped per its exit-77
  contract because clang-tidy is absent in WSL).

## Aether v1.2.2-pre-alpha (2026-12-20) — prerelease

Patch release (maintenance only): `tools/check_arch.py` vendored at the skill's canonical
1.5.2 (the architecture gate re-runs clean on this repo), and the `device_fault_*.bin` GPU
fault dumps are ignored. Released with the family.

## Aether v1.2.1-pre-alpha (2026-12-19) — prerelease

Data-only release. Two asset libraries carried `transmission_depth` values authored in the
pre-v1.1.0 metre convention and were missed by the by-provenance length migration, so the
v1.1.0 centimetre reinterpretation made their glass absorb about 100x too much (the reported
black `dragon_teapot`). Both are migrated to OpenPBR's units while preserving the authored
physical values: `dragon_teapot` 0.35 → 35.0, `openpbr_advanced` 0.60/0.40 → 60.0/40.0 cm.
Verified: the dragon re-render restores the emerald glass (green-excess +41.2 against the
broken −11.7; the working history +37.7/+37.9); 215/215 tests pass.

The four-view Shader Playground scene package needed **no** migration: its length values are
verbatim the Adobe `.mtlx` authoring in OpenPBR's units (bottle 0.25, paper 0.05, OJ 4,
bubbles 2000/0.3, pacifierRubber 0.49686 match the source exactly), and an audit sweep that
"fixed" 12 of its materials against a wrong default-value hypothesis was disproven by that
source and reverted in full. No v1.2.0 release was cut for Aether (the family's v1.2.0 change
was CI-only, untagged `487f8f1`); this release joins the family line at v1.2.1-pre-alpha, a
patch release of fixes only.

It is a prerelease and is released together with Harmonia, Hyperion and Theia
v1.2.1-pre-alpha.

## Aether v1.1.0-pre-alpha (2026-12-07) — prerelease

Minor release of the file format and its tools. A material is OpenPBR Surface 1.1.2 exactly — in
name, type, default and unit — and the Blender exporter writes Blender's OpenPBR node. It is a
prerelease: the Shader Playground alignment of the renderers is not complete. It is released
together with Harmonia, Hyperion and Theia v1.1.0-pre-alpha.

### OpenPBR Surface 1.1.2, in name, type, default and unit

- **Units.** `transmission_depth` and `subsurface_radius` are centimetres, `thin_film_thickness`
  micrometres and `emission_luminance` nits, stored verbatim. A renderer that works in another unit
  converts when it loads: `kMetresPerOpenPbrLength` and `kNanometresPerOpenPbrThickness` in
  `src/aether/types/MaterialDesc.hpp`. Three conventions were mixed before: the defaults module
  wrote metres and nanometres, the MaterialX and USD converters wrote what the document held, and
  the probe scenes were authored in OpenPBR's units and rendered without their absorption and
  without their thin film.
- **Texture keys** are `map_<OpenPBR input>`: `map_geometry_normal` (was `map_normal`),
  `map_geometry_coat_normal`, `map_geometry_tangent`, `map_geometry_coat_tangent`,
  `map_specular_roughness` (was `map_roughness`), `map_base_metalness` (was `map_metalness`) and
  `map_geometry_opacity` (was `map_opacity`), each with its `_colorspace` key. `map_orm` stays as
  it is. The alias `normalise()` is gone.
- **Vector inputs.** `geometry_normal`, `geometry_tangent`, `geometry_coat_normal` and
  `geometry_coat_tangent` are value inputs; the zero vector, their default, is the geometry's own
  normal and tangent.
- **`emission_as_light_source` is removed.** It was a renderer hint that had become a material
  parameter; OpenPBR has no switch that makes emission visible only. Every emitter is a light
  source.
- **Unknown keys** are reported on stderr and ignored instead of being dropped silently.

### Tools

- `tools/scene_to_aether/openpbr.py` is the parameter reference as code, the one table every
  frontend shares; `tests/test_openpbr_table.py` pins it to the converters' defaults and to the
  keyword tables of the loader.
- The Blender add-on 1.7.0 requires Blender 5.4 or newer, the first release with the OpenPBR
  Surface node, and exports the materials whose surface is that node: an unlinked socket as its
  value, an image as a map, a length as the same physical length. A node graph without an exact
  equivalent stops the export before a file is written and names its node; nothing is approximated
  ([tools/README.md](tools/README.md#openpbr-materials)).
- `usd_to_aether` reads the authored normals of a stage; scenes converted before were rendered with
  generated normals.

### Scene downloads (separate from this release)

Two converted scenes as a separate download, not part of this release: the pre-release entry
`scenes-v1.1.0-pre-alpha` of this repository carries them, TOML only, to be loaded with the engine.
Both carry their license and attribution notices and no mesh, texture or environment file.

- `OpenPBRShaderPlayground_Aether_v1.1.0-pre-alpha.zip`: the four views of the OpenPBR Shader
  Playground (59 TOMLs); 136,975 bytes, SHA-256
  `2160bca4489677f999d8e59f1d9a889b3e6cac7f04c406ccecf13adfaef5cd82`.
- `AmazonLumberyardBistro_Aether_v1.1.0-pre-alpha.zip`: the Bistro exterior and wine cellar in the
  real-time ray-traced configuration — static and without the analytic light for rasterization
  (6 TOMLs); 272,508 bytes, SHA-256
  `133ee4c29623b9abeaf2d2db422b68f8251af207f4325204e2ac4a5c0f2b03ad`. The interior is not included: its lighting is
  too dark to render as authored (the notice in the package has the measurements).

### Verification

- CTest: **205/205**.
- Converter suites: `scene_to_aether` **26**, the OpenPBR table **118**, glTF **26 + 39**,
  MaterialX **17** golden conversions and **111** graph checks, USD **55**.
- In Blender 5.4.0 Alpha: the OpenPBR material script **264** checks; the default, camera, mesh and
  light scripts pass; all **11** fixture scenes of `test_scenes.py` export and validate.
- clang-format 22.1.3 and `ruff` report no finding.

### Upgrade notes

- Rename the texture keys listed above in every material library written for v1.0.0.
- Convert lengths: a value in metres becomes `× 100`, one in nanometres `× 0.001`; a value that was
  already in OpenPBR's unit stays.
- Remove `emission_as_light_source`: an emitter that was visible only now lights the scene. To keep
  a look, lower its `emission_luminance`.
- A renderer built against Aether v1.0.0 reads a new library wrongly (unknown keys, lengths a
  hundred times off). Use Harmonia, Hyperion and Theia v1.1.0-pre-alpha with this release.

## Aether v1.0.0-pre-alpha (2026-11-28) — prerelease

Pre-alpha development snapshot and GitHub backup. Adds ACEScg/`lin_ap1_scene` material, texture,
light and working-space tokens, scene-wide camera `exposure_compensation_ev`, and the reusable
OpenPBR asset-preparation tools. The release carries the modified OpenPBR Shader Playground
Aether-format package as a separately licensed release asset; the release description records its
size, redistribution, and attribution requirements.

Verification: **206/206** CTest tests, **111** graph checks, **17** golden conversions, **5**
lat-long checks, and **6** USD-audit checks pass. This is a prerelease, not a claim that every
OpenPBR renderer or every material/camera configuration is fully conformant.

## Aether v1.0.0 (2026-11-26) — stable release

Stable public baseline of the GPU-agnostic file-format library. It coordinates with slang-math
v1.0.0 and with the Harmonia v1.0.0 family.

- Removed deterministic analyzer findings in scene parsing and skinning.
- Adopted the strict documentation-reference checks.
- The architecture check and the dead-code check report no findings.

Verification: full suite **168/168**; `verify-full`, `check_arch`, `check_dead` and
`check_docs_refs --strict` clean.

## Aether v0.12.0 (2026-11-24) — minor release

Family version-alignment release accompanying Harmonia's shared camera-assembly work. No Aether
source changes. Project version and slang-math pin are 0.12.0.

## Aether v0.9.0 (2026-11-16) — minor release

File-format library release that carries the deformation schema, consumed by Harmonia v0.8.0,
Theia v0.9.0 and Hyperion v0.8.0.

### Skinning

- `[[skin]]` block with `node`, `joints`, per-joint row-major `inverse_bind`, per-vertex
  `bone_indices` and `bone_weights`, and `blend = "lbs"` or `"dqs"` (default `"lbs"`), with full
  parser validation.
- `SceneDesc::nodeWorlds` exposes the world matrix of every node, filled by the node resolution.
- `SceneAnimator::evaluateSkins` and `evaluateSkinsAtTick` produce the object-space skin
  matrices `inverse(nodeWorld) * jointWorld * inverseBind`.
- `validateSkinVertexCounts` checks the per-vertex row counts when the scene is loaded.
- `deformSkinLbs` is the CPU reference for linear blend skinning (glTF weight normalization,
  normals blended as directions).
- `deformSkinDqs` is the CPU reference for dual-quaternion skinning (rigid, scale dropped). It
  uses the dual quaternions of `skinDualQuaternions`, which the renderer staging calls as well, so
  CPU and GPU share one extraction.

### Morph targets

- `[[morph]]` block with `mesh`, `name`, optional `weight` and per-vertex position `deltas`;
  procedural spheres are rejected at parse time.
- Weight tracks with the target `morphs/<mesh>/<name>`; `SceneAnimator::evaluateMorphWeights` and
  `evaluateMorphWeightsAtTick`.
- `deformMorphs` computes `p' = p + sum(w * delta)`; positions only.

### Blender exporter

- Version 1.4.0, deformation export: armature bones as `<armature>::<bone>` nodes, `[[skin]]`
  blocks with the four strongest same-named vertex-group weights per vertex and the chosen blend
  mode, `[[morph]]` blocks with morph weight tracks. Per-vertex rows follow the importer's
  deduplicated vertex order (6 face corners become 4 imported vertices); `tests/test_blender_roundtrip.cpp`
  checks this against the committed fixtures (commit 603042c).
- Version 1.5.0, camera bound to a node: `[camera] node = "<id>"` with `SceneAnimator::evaluateCamera`
  and `evaluateCameraAtTick`. Camera nodes are rotated instead of conjugated, so
  `forward = rotation * (0, 0, -1)` is the true aim. Example scenes `camera_orbit` and
  `skinned_orbit`, rendered with the `--frame` seek of the renderers (commit bc8e4eb).
- Version 1.6.0: pose-bone animation tracks, the scene-level render, tonemap, post-tonemap and
  metadata options, node descriptions and tags, per-sub-mesh material bindings, mesh bounds and
  link tables.

### MaterialX OpenPBR examples

The ten official MaterialX OpenPBR examples, each verified to be a flat document (no node graphs),
merged into `assets/openpbr_mtlx.materials.toml` with the showcase scene `assets/openpbr_mtlx.scene.toml`;
the converter's golden tests pass 17/17 (commit 9ee4e7a).

### Tests

`ctest`: **150/150** (new: 21 skinning tests, 19 morphing tests, 8 dual-quaternion tests, 3
blend-key tests).

### Upgrade notes

- The release is additive: existing scenes parse unchanged (`blend` defaults to `"lbs"`).
- Consumers call `validateMorphVertexCounts` and `validateSkinVertexCounts` when they load a
  scene. `deformMorphs`, `deformSkinDqs` and `skinDualQuaternions` are the reference for the GPU
  paths.
