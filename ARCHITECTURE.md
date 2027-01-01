# Architecture

This document is the detailed design of Aether, the file-format library of the family: its two
layers, its module contract, the pipeline that turns a scene file into descriptors, the CPU
evaluation of animation, and the inventory of files, loaders and tools. How Aether sits in the
whole engine (the five repositories, the layer stack of the engine, the data path from asset to
pixel) is described once, in [Harmonia's ARCHITECTURE.md][harmonia-arch]; this document does not
repeat it. The file format itself is specified in [README: File format
reference](README.md#file-format-reference), the tools in [tools/README.md](tools/README.md).

Aether has two layers. `aether/types` holds the plain data types and includes nothing else from
this repository; `aether/format` holds the parsers and the CPU evaluation and consumes the types.
Aether sits below Harmonia in the family, holds GPU-agnostic data only, and an
include of a sibling repository (`harmonia/`, `theia/`, `hyperion/`) is a hard violation. There
is no `include/` directory: the public headers live under `src/aether/` and are exported with
`target_include_directories(aether PUBLIC src)`.

The two diagrams between the `check_arch` markers are generated from the contract by
`tools/check_arch.py --diagram`, compared with it on every run and not edited by hand. The
hand-written diagram is written for Mermaid v13 with the grid layout, like every diagram of the
family.

[harmonia-arch]: https://github.com/McNopper/Harmonia/blob/main/ARCHITECTURE.md

<!-- check_arch: diagram BEGIN -->
### the layers

```mermaid
block-beta
    columns 2
    format["format"]:2
    types["types"]
    space
```

### layer format - the modules

```mermaid
block-beta
    columns 2
    aether_format["aether/format"]:2
```

### layer types - the modules

```mermaid
block-beta
    columns 1
    aether_types["aether/types"]
```
<!-- check_arch: diagram END -->

## The machine contract

```arch
scan: src
extensions: .hpp, .cpp
exclude: build, _deps, .git
unclassified: error
external: slang-math, toml++
forbidden: harmonia, theia, hyperion
quotes_relative: true
repo_fallback: false
cycles: true
namespace_root:
namespace_module:
namespace_require:
unresolved: info
within_layer: deny              # undeclared same-layer edges: violations
kind: library                   # public API surface: volume judged per file
header_size: error               # the standing bloat rule (hard gate)
smells: report                 # report-only

layer types
layer format

module aether/types in types
module aether/format in format

allow aether/format -> aether/types
```

The keys of the block mean the same in every repository of the family;
[Harmonia's ARCHITECTURE.md, The machine contract][harmonia-contract] explains them.
Aether-specific lines:

- `forbidden: harmonia, theia, hyperion`: an include that names a sibling repository is a hard
  violation. Aether is the bottom of the family except for slang-math.
- `external: slang-math, toml++`: the two dependencies. The only external include of
  `aether/types` is slang-math (`Math.hpp` aliases its types as `Vec2`, `Vec3`, `Vec4`, `Quat`,
  `Mat4`).
- `kind: library`: a module without a consumer inside this repository is public API, not dead
  code.
- The namespace knobs are not set; the namespace check is switched off.

Includes inside one module are free; only the edge `aether/format -> aether/types` is declared.
`tools/validate.cpp` and the tests sit outside the scanned root; they use the public headers.

[harmonia-contract]: https://github.com/McNopper/Harmonia/blob/main/ARCHITECTURE.md#the-machine-contract

## The modules

| Module | Files | Role |
|--------|-------|------|
| `aether/types` | `SceneDesc.hpp`, `MaterialDesc.hpp`, `MeshData.hpp`, `OpacityMicromap.hpp`, `TextureColorSpace.hpp`, `AnimationPose.hpp`, `Math.hpp` | Plain data structures: `SceneDesc` with its camera, mesh, instance, node, skin, morph, animation-track and light descriptors; `MaterialDesc` with every OpenPBR 1.1.2 input by name, default and unit; `MeshData`; `OpacityMicromapData`; the texture color spaces; `SkinPose` and `CameraPose`, the evaluated poses the reader layer returns; the slang-math aliases. No parser, no Vulkan |
| `aether/format` | `SceneParser`, `SceneSettings` (the five settings sections and their presets), `MaterialLibrary` with `MaterialKwTables.hpp`, `ObjImporter`, `OmmImporter`, `NodeGraph`, `SceneAnimator`, `Skinning`, `Morphing`, `toml_readers.hpp` | Parsers for every file type, the node-graph resolution and the CPU evaluation of animation, skinning and morph targets. External includes: toml++ and slang-math |

## The loading pipeline

A scene is loaded in one pass by `SceneParser::parse()`, which hands the result to Harmonia's
`SceneLoader`. The columns are the four kinds of input.

```mermaid
---
config:
  layout: grid
---
flowchart TB
  classDef file fill:#fff8e1,stroke:#f9a825,stroke-width:1px,color:#5d4037
  classDef fmt fill:#e8eaf6,stroke:#3f51b5,stroke-width:1px,color:#1a237e
  classDef typ fill:#ede7f6,stroke:#5e35b1,stroke-width:1px,color:#311b92
  classDef ext fill:#fafafa,stroke:#757575,stroke-width:1px,stroke-dasharray:6 4,color:#424242
  classDef hdr fill:none,stroke:none,color:#616161,font-weight:bold

  H1["scene"]@{ row: 1, column: 1 }
  H2["materials"]@{ row: 1, column: 2 }
  H3["meshes"]@{ row: 1, column: 3 }
  H4["opacity"]@{ row: 1, column: 4 }

  F1["*.scene.toml<br/>camera, render and tonemap presets"]@{ row: 2, column: 1 }
  F2["*.materials.toml"]@{ row: 2, column: 2 }
  F3[".obj"]@{ row: 2, column: 3 }
  F4[".micromap.toml and .omm"]@{ row: 2, column: 4 }
  P1["SceneParser<br/>toml++, five settings sections,<br/>node graph"]@{ row: 3, column: 1 }
  P2["MaterialLibrary<br/>OpenPBR keyword tables"]@{ row: 3, column: 2 }
  P3["ObjImporter<br/>triangles, sub-meshes, normals"]@{ row: 3, column: 3 }
  P4["OmmImporter"]@{ row: 3, column: 4 }
  T1["SceneDesc<br/>nodes, meshes, instances, lights,<br/>animation tracks, skins, morphs"]@{ row: 4, column: 1 }
  T2["MaterialDesc<br/>every OpenPBR input, verbatim"]@{ row: 4, column: 2 }
  T3["MeshData<br/>vertices, indices, groups"]@{ row: 4, column: 3 }
  T4["OpacityMicromapData"]@{ row: 4, column: 4 }
  E["CPU evaluation<br/>SceneAnimator, Skinning, Morphing"]@{ row: 5, column: 1 }
  E1["evaluated SceneDesc,<br/>SkinPose, morph weights"]@{ row: 6, column: 1 }
  C["Harmonia SceneLoader<br/>uploads to the GPU (other repository)"]@{ row: 7, column: 2 }

  F1 --> P1
  F2 --> P2
  F3 --> P3
  F4 --> P4
  P1 --> T1
  P2 --> T2
  P3 --> T3
  P4 --> T4
  T1 --> E
  E --> E1
  E1 --> C
  T2 --> C
  T3 --> C
  T4 --> C

  class F1,F2,F3,F4 file
  class P1,P2,P3,P4,E fmt
  class T1,T2,T3,T4,E1 typ
  class C ext
  class H1,H2,H3,H4 hdr
```

`SceneParser::parse()` reads a scene file in this order and returns no result, with the library's
error text, at the first failure:

1. toml++ parses the file (`TOML syntax error: …` on a syntax error).
2. `material_libraries` records the material files the scene refers to.
3. The five settings sections (`render`, `camera`, `tonemap`, `post_tonemap`, `haze`) are
   resolved: a `reference` names a preset searched in the scene file's directory first and then
   in the assets directory given to the parser; the preset's keys are applied first and the
   inline keys on top, and a reference that is missing, not valid TOML or not a non-empty
   string fails the parse with the reason (no silent fallback). `[render]` also carries the
   stage toggles into `SceneDesc::renderStages` (interpretation belongs to the consumer).
   Then the haze and the environment rotation are validated.
4. `[meta]` and its links are read.
5. `[[mesh]]` and `[[instance]]` are parsed; the thin-lens keys are validated.
6. `[[node]]` entries are parsed and `resolveNodes()` validates the graph (a duplicate id, an
   unknown parent or a cycle fails), compounds the transforms and appends the instances.
7. The camera's node binding is checked; skins, morphs, animation tracks and lights are parsed.

The material libraries, the OBJ meshes and the opacity micromaps are not read by the scene
parser: `SceneLoader` loads each `mtllibs` entry with `MaterialLibrary`, each mesh with
`ObjImporter` and each micromap with `OmmImporter`, and checks the skin and morph vertex counts
against the imported meshes before anything is uploaded.

## The CPU evaluation

Aether evaluates time-dependent data on the CPU and leaves the descriptors it read untouched.
`SceneAnimator` samples the animation tracks (step, linear and cubic-spline interpolation;
clamp, loop and ping-pong modes) through a constexpr registry of target bindings and compounds
the node graph again:

| Evaluation | Entry points | Result |
|------------|--------------|--------|
| Animation and node graph | `evaluate`, `evaluateAtTick` | a `SceneDesc` whose nodes and instances carry the tick's transforms |
| Camera | `evaluateCamera`, `evaluateCameraAtTick`, `cameraPoseFromEvaluated` | the camera pose, node-bound or from the static placement |
| Skins | `evaluateSkins`, `evaluateSkinsAtTick`, then `deformSkinLbs`, `deformSkinDqs`, `skinDualQuaternions` | a `SkinPose` (joint matrices in mesh object space) and the deformed vertices |
| Morph targets | `evaluateMorphWeights`, `evaluateMorphWeightsAtTick`, then `deformMorphs` | the weights and the deformed vertices |

Not evaluated on the CPU: textures (paths are recorded and Harmonia loads them), materials
(values are clamped at load and recorded verbatim in the color space of their library; the
consumer converts) and lights (validated, not converted). `validateSkinVertexCounts` and
`validateMorphVertexCounts` run once at load time with the imported vertex counts.

## Files, loaders and the public API

| Extension | Read by | Produced by |
|-----------|---------|-------------|
| `*.scene.toml` | `SceneParser` | `blender_to_aether`, `usd_to_aether`, `gltf_to_aether`, hand |
| `*.materials.toml` | `MaterialLibrary` | `blender_to_aether`, `mtlx_to_aether`, hand |
| `*.camera.toml`, `*.render.toml`, `*.tonemap.toml` presets | `SceneParser` through `reference` | `blender_to_aether`, `assets/presets` |
| `.obj` | `ObjImporter` (triangles only; sub-meshes split at `o`, `g`, `usemtl`; a corner without a normal gets the area-weighted geometric normal) | Blender's OBJ export, `obj_transform.py` |
| `.micromap.toml` and `.omm` | `OmmImporter` | `omm_bake.py`, the Blender exporter |
| `.mtlx`, `.gltf`, `.glb`, `.usd` | the authoring tools only (never the library) | external |

What Harmonia consumes, through `aether::aether`: `SceneParser::parse`, `MaterialLibrary`
(`load`, `get`, `getOrDefault`, `size`, `materials`, `meta`), `ObjImporter::parse`,
`OmmImporter::parse`, the evaluation entry points of the table above, the deformation and
validation functions, the unit constants (`kScaleFloor`, `kMetresPerOpenPbrLength`,
`kNanometresPerOpenPbrThickness`) and the CMake variable `AETHER_ASSETS_DIR`. `resolveNodes`,
`parseMorphs` and `parseAnimations` are shared machinery behind the parser, not public API.

## The authoring tools

The tools turn DCC formats into the Aether format and check the result; every tool is described
with its options and exit codes in [tools/README.md](tools/README.md).

| Tool | Input | Output |
|------|-------|--------|
| `blender_to_aether` (with the `scene_to_aether` intermediate representation) | a Blender scene | a scene file, a camera preset, one OBJ per mesh, optionally a material library with textures and baked opacity micromaps |
| `usd_to_aether` | a composed USD stage | a scene file; materials through `mtlx_to_aether` |
| `gltf_to_aether` | `.gltf` or `.glb` | a scene file; with `--convert-materials` an approximate OpenPBR material library and a report |
| `mtlx_to_aether` | `.mtlx` | a material library with a texture package and a manifest |
| `omm_bake.py` | an OBJ and an opacity material | an `.omm` file and its `.micromap.toml` |
| `obj_transform.py`, `obj_bounds.py`, `rotate_latlong.py`, `blender_usd_audit.py` | OBJ, EXR, USD | transformed OBJ, a `bounds` block, a rotated environment map, a JSON metadata audit |
| `test_scenes.py` | headless Blender | the deterministic fixture scenes and their expected values |
| `aether-validate` (`tools/validate.cpp`) | a scene file | exit 0 accepted, 1 rejected with the library's exact error, 2 usage error |
| `check_arch.py`, `check_dead.py`, `check_tidy.py`, `coverage.py` | the sources | the repository checks every repository of the family carries |

## Running the check

```bash
python tools/check_arch.py            # the check
python tools/check_arch.py --report   # plus the layer stack and the measured module graph
python tools/check_seams.py --repo .  # the seam gate: the include rules of tools/check_seams.toml
```

The check is registered as the CTest test `test_arch` in every checkout, because the engine is
vendored in `tools/`; the CI lint job runs it together with the documentation gate
`test_docs_refs`. The output lines and the exit codes are the same in every repository and
are described in Harmonia's `tools/README.md`.

## Changing the contract

1. Edit the `arch` block: the layers, the modules or the `allow` edges.
2. Run `python tools/check_arch.py --diagram` to regenerate the two diagrams from the rules.
3. Run the check; it also fails when the diagrams no longer match the rules.

To draft a contract for a new structure, `python tools/check_arch.py --derive` writes an
`ARCHITECTURE.md` from the include graph it measures. The procedure is the same in every
repository of the family; [Harmonia's ARCHITECTURE.md][harmonia-change] describes it once.

[harmonia-change]: https://github.com/McNopper/Harmonia/blob/main/ARCHITECTURE.md#changing-the-contract
