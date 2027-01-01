# AGENTS.md — Aether

Short orientation for coding agents working in this repository. The reference for people is
the [README](README.md); this file points the way and lists the facts that are easy to get wrong.
Roadmap, known limitations and release rules are in [PLAN.md](PLAN.md).

## What this repository is

**Aether** is the **file-format library** of a five-repository family. It defines
scenes, materials, cameras, presets (TOML) and the asset loaders, and it evaluates animation,
skinning and morph targets on the CPU. It holds **GPU-agnostic** data only: no renderer code, no
Vulkan, no GPU-optimized layouts.

```mermaid
---
config:
  layout: grid
---
flowchart LR
    SM["slang-math<br/>math"]@{ row: 2, column: 1 }
    A["<b>Aether</b><br/>file format (this repository)"]@{ row: 2, column: 2 }
    H["Harmonia<br/>shared Vulkan library"]@{ row: 3, column: 3 }
    Hy["Hyperion<br/>offline path tracer · reference renderer"]@{ row: 2, column: 4 }
    T["Theia<br/>real-time renderer"]@{ row: 4, column: 4 }
    SM --> A
    SM --> H
    A --> H
    H --> Hy
    H --> T
```

- **Hyperion** is the offline path tracer, the reference renderer; **Theia** is the real-time
  accumulation path tracer that converges to Hyperion.
- Harmonia, Hyperion and Theia consume Aether through CMake **FetchContent** and link
  `aether::aether`.
- Aether never references the renderers. Renderer-aware tooling (such as
  `Harmonia/tools/compare_renders.py`) lives in Harmonia, not here.
- Current release: **`v1.3.0-pre-alpha`** (`project` version `1.3.0`); `slang_math` pinned to
  `GIT_TAG v1.0.0-pre-alpha` (`v1.15.2` GoogleTest fallback in `tests/CMakeLists.txt`).
  Aether is CPU-only, so CI runs `ctest` on Windows and Linux.

## Where to read

| Topic | Document |
|-------|----------|
| File format: scenes, node graph, animation, skins, morph targets, materials, OBJ, opacity micromaps | [README.md](README.md#file-format-reference) |
| Build, tests, lint, coverage, consuming Aether | [README.md](README.md#building) |
| Authoring tools and the scene validator | [tools/README.md](tools/README.md) |
| Aether's detailed design: module layers and include rules, the loading pipeline, the CPU evaluation, the files and tools | [ARCHITECTURE.md](ARCHITECTURE.md) |
| The architecture of the whole engine (system, software; static and dynamic views) | [Harmonia's ARCHITECTURE.md](https://github.com/McNopper/Harmonia/blob/main/ARCHITECTURE.md) |

## Assets

`assets/` is the canonical asset tree; the CMake variable `AETHER_ASSETS_DIR` points at it. Files
are TOML with keys spelled in full words. Material colors are linear, in the library's
`colorspace` (`lin_rec709_scene` default, `lin_rec2020_scene` or `lin_ap1_scene`); Aether records
them verbatim and the consumer converts to the working color space.

- **OpenPBR Surface 1.1.2 verbatim — name, type, default and unit.** Units: `transmission_depth`
  and `subsurface_radius` in centimeters, `thin_film_thickness` in micrometers (0.5 µm default),
  `emission_luminance` in nits. Never add renderer-specific material keys or change a unit/name
  to match a renderer (41 `map_*` texture keys, one for every OpenPBR input except the Boolean
  `geometry_thin_walled`, plus the packed `map_orm`; plus 4 separate vector keys `geometry_normal`,
  `geometry_tangent`, `geometry_coat_normal`, `geometry_coat_tangent` - vector keys are not map
  aliases; each map carries format-level sampling metadata keys - `_colorspace`, `_uv_scale`,
  `_uv_rotation`, `_uv_translation`, `_wrap_u`, `_wrap_v`, `_filter`, `_projection` - which are
  never shading parameters). `model`, `colorspace`, `description`, `tags` and `[meta]` are
  metadata (`[meta]` is never a material). Full parameter tables:
  [Material libraries](README.md#material-libraries), the sampling keys:
  [Texture metadata](README.md#texture-metadata).
- **Distance haze (`[haze]`)** is scene transport, not postfx: `density` and `height` must be
  given together (non-negative finite density, positive finite height). Details:
  [Settings sections](README.md#settings-sections).
- **Analytic lights (`[[light]]`)**: `point`/`spot`/`rect`/`directional`, local -Z emission
  axis, unit matched to type (candela/lumen, nit, lux), strict whole-light validation with named
  errors (no sky light type; sky stays in `[render]`). Schema:
  [Analytic lights](README.md#analytic-lights); Blender watts conversion:
  [tools/README.md](tools/README.md#lights).


### FetchContent asset trap (it bites every asset edit)

Hyperion and Theia read their FetchContent copy at `<Renderer>/build/_deps/aether-src/assets/`,
not this working tree, unless configured with `-DFETCHCONTENT_SOURCE_DIR_AETHER=<path>` (or given
the edit in `_deps`). Symptom when forgotten: two "different" renders give **byte-identical
metrics**. Details: [Using Aether from another project](README.md#using-aether-from-another-project).

### Render presets & sample counts (the low-spp reference trap)

IBL scenes (`openpbr_*`, `shaderball_*`, `dragon_teapot`) use 64–256 spp presets, so render the
Hyperion reference at `--spp 256` for parity comparisons — a low-spp reference measures Monte-Carlo
**noise**, never scene truth. Presets: [Preset references](README.md#preset-references) and
[Example scenes](README.md#example-scenes).

## Build and test

```powershell
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release `
      -DCMAKE_C_COMPILER=clang-cl -DCMAKE_CXX_COMPILER=clang-cl `
      -DCMAKE_TOOLCHAIN_FILE="<vcpkg-root>/scripts/buildsystems/vcpkg.cmake"
cmake --build build
ctest --test-dir build --output-on-failure
```

The preset flow is equivalent: `cmake --preset win`, `cmake --build --preset win`,
`ctest --preset win`. `ctest -LE analysis` runs the tests without the `analysis` label.
Clean-tree baseline (`tests/CMakeLists.txt` tracked, no `skip-worktree`): 240 non-`analysis`
tests (238 gtests + 2 `aether-validate` CLI tests) plus the `analysis` tests `test_tidy`,
`test_arch`, `test_docs_refs`, `test_seams`, `test_check_seams`, `test_check_dead` (always registered; their engines
are vendored in `tools/`), `test_mermaid` (where Node and the Mermaid install exist) and
`test_dead` (where the sibling checkouts exist). The earlier measured **217/217** on Windows
here predates the vendoring (`test_tidy` and `test_arch` enabled, 0 skipped). `test_tidy` skips
on Linux (`vswhere` clang-tidy lookup); see [Testing](README.md#testing).

## Checks

| Check | Command |
|-------|---------|
| clang-tidy | `python tools/check_tidy.py` (ctest `test_tidy`) |
| Architecture contract | `python tools/check_arch.py` (the rules in [ARCHITECTURE.md](ARCHITECTURE.md)) |
| Seam contract | `python tools/check_seams.py` (the rules in `tools/check_seams.toml`; ctest `test_seams`) |
| Dead code | `python tools/check_dead.py --family ..` (`--family` rescues cross-repo consumers) |
| Lint (same as CI) | clang-format **22.1.3** (CI-pinned), cppcheck (`error` severity fails), ruff, bandit, actionlint, yamllint |

All CI jobs are blocking: lint, build and test on Windows and Linux, and coverage. Local commands:
[README: Testing](README.md#testing) and [tools/README.md](tools/README.md#repository-checks).
Markdown links and backticked file paths must resolve (`docs-refs` with `.check-docs-refs.toml`).

## Scene validation loop: `aether-validate`

After editing a scene file, run `build\aether-validate.exe <scene.toml>` (target `aether-validate`)
instead of checking TOML by hand: exit 0 accepted, 1 rejected (prints the library's exact error),
2 usage error. It reads the scene TOML only (not OBJ or material files). Flags and output:
[Checking a scene file](README.md#checking-a-scene-file).

## Conventions

- Commit per repository, but do **not** push unless asked. Release order: slang-math → Aether →
  Harmonia → Hyperion and Theia; annotated tags pushed with commits; GitHub Release published as
  a prerelease only after hosted `Build` CI passes on `windows-latest` and `ubuntu-26.04` on the
  exact release commit ([PLAN.md, Release rules](PLAN.md#release-rules)).
- A change is done when the tests pass and the build is warning-clean (warnings are errors; a
  warning is fixed at its cause, never silenced). A release additionally passes `verify-full`.
- Defects are fixed in the code that owns them as soon as they are known; no per-scene hacks.
- OBJ winding must be outward-facing (counter-clockwise seen from outside); inward winding renders
  black (Hyperion derives emissive-triangle normals from winding). A sub-mesh keeps both `o`/`g`
  and `usemtl` names ([Instances and material bindings](README.md#instances-and-material-bindings)).
- Includes go only from `aether/format` to `aether/types`, along the declared edge, without cycles.
- Markdown follows the code: backticked file paths and relative links in `*.md` files must exist
  (`check-docs-refs`, configured by `.check-docs-refs.toml`). Full rules:
  [Conventions](README.md#conventions).
