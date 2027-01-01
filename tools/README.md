# Aether authoring tools

Helper tools for authoring and preparing Aether assets: scenes, materials and geometry. Most Python
tools use the standard library only and need no build step; the MaterialX graph/packaging tools also
use NumPy and Pillow, `usd_to_aether` needs OpenUSD's `pxr`, and `tools/rotate_latlong.py` uses OpenEXR for file I/O. `aether-validate` is a small C++
program built together with the library. The file format the tools write is described in the
[repository README](../README.md#file-format-reference).

Blender has no OpenPBR surface. The intended workflow with Blender is therefore:

1. Lay out the scene in Blender and export the geometry, the scene and the camera.
2. Author the OpenPBR materials as TOML, by hand or with the MaterialX converter - or give the
   materials in Blender 5.4 or newer the OpenPBR node as their surface and let the exporter write them.
3. Reference the material library from the exported scene and render it with Theia or Hyperion.

| Tool | Purpose |
|------|---------|
| [`aether-validate`](#scene-validator-aether-validate) | Check a scene file the way the library reads it |
| [`blender_to_aether`](#blender-scene-exporter-blender_to_aether) | Export a Blender scene: scene TOML, camera preset, OBJ files, animation, skinning, morph targets |
| [`usd_to_aether`](#direct-usd-scene-converter-usd_to_aether) | Convert composed OpenUSD directly to Aether, including OpenPBR/MaterialX graphs |
| [`gltf_to_aether`](#scene-only-gltf-converter-gltf_to_aether) | Convert glTF/GLB scenes and geometry; use external OpenPBR materials |
| `scene_to_aether` | Shared import-neutral IR, transform/UV rules, default material and scene/OBJ writers |
| [`tools/blender_usd_audit.py`](#usd-metadata-audit) | Read composed USD bindings, UVs, visibility, matte flags, lights and cameras without importing the scene |
| [`tools/rotate_latlong.py`](#lat-long-environment-rotation) | Rotate an equirectangular EXR by XYZ Euler degrees without changing radiance |
| [`mtlx_to_aether`](#materialx-to-toml-converter-mtlx_to_aether) | Convert an OpenPBR MaterialX library to a TOML material library |
| [`obj_transform.py`](#obj-transform-obj_transformpy) | Rotate, translate or scale an OBJ file |
| [`obj_bounds.py`](#obj-bounds-obj_boundspy) | Compute the bounding box of an OBJ file as a `bounds` block |
| [`omm_bake.py`](#opacity-micromap-baker-omm_bakepy) | Bake an opacity micromap from an OBJ file and an opacity texture |
| [`test_scenes.py`](#test-scenes-test_scenespy) | Generate deterministic test scenes in headless Blender |
| [`gen_openpbr_probe.py`](#openpbr-parity-probe-suite-gen_openpbr_probepy) | Generate the OpenPBR parity-probe scenes: a checkered sweep and one shader ball per material and lighting |
| [Repository checks](#repository-checks) | Architecture, documentation references, dead code, clang-tidy and coverage scripts |

The scripts run with Python 3.11 or newer; `tools/omm_bake.py` needs the `tomllib` module that
Python 3.11 introduced.

## Scene validator: `aether-validate`

`aether-validate` is a thin command line over `aether::SceneParser::parse` with no validation logic
of its own. A green summary means exactly "the library accepts this file", including the checks of
the node graph, skins, morph targets, animation tracks and analytic lights. It is built only when
Aether is the top-level project.

The light count of the summary is itself tested: `tests/fixtures/lights.scene.toml` holds one light
per type and must report `4 lights`, and `tests/fixtures/lights_rejected.scene.toml`, a rect light
in candela, must be refused with exit code 1 (two CTest cases next to the unit tests).

```powershell
cmake --build build --target aether-validate
build\aether-validate.exe assets\cornell_classic.scene.toml        # summary line
build\aether-validate.exe assets\camera_orbit.scene.toml --tree    # plus the node hierarchy
build\aether-validate.exe assets\camera_orbit.scene.toml --all     # plus every resolved instance
```

```text
aether-validate <scene.toml> [--tree] [--all]
```

| Argument | Output |
|----------|--------|
| none | One summary line: `✔ scene OK — <n> instances, <n> meshes, <n> nodes, <n> material libraries, <n> lights`; a second line with the animation count follows when the scene has a `[meta]` table |
| `--tree` | The node hierarchy below the summary, two spaces of indent per level; a meshed node shows `[mesh: <name>]` |
| `--all` | Every resolved instance below the summary: index, mesh, translation, quaternion, scale and whole-mesh material (`-` when none) |

The instance list is the resolved one: flat `[[instance]]` blocks first, then one entry per meshed
node with its world transform.

| Exit code | Meaning |
|-----------|---------|
| 0 | The library accepts the file |
| 1 | The library rejected it; the `✘` line quotes the library's error message |
| 2 | Usage problem: missing or unknown argument, extra argument, or the path is not an existing regular file |

The tool reads the scene file only. It does not open the OBJ files, the material libraries or the
micromap descriptors, so a broken material reference or a wrong per-vertex row count is not caught
here; the scene loader reports those.

## Blender scene exporter: `blender_to_aether`

A Blender add-on (File > Export > **Aether Scene (.scene.toml)**) for Blender 5.4 or newer, the first
release with the OpenPBR Surface node; tested with Blender 5.4.0 Alpha. One export writes into the
directory of the chosen scene file:

1. `<name>.scene.toml` — the scene: one `[[mesh]]` block per unique mesh and one `[[node]]` block
   per exported object, plus, as needed, `[[skin]]`, `[[morph]]`, `[animation_clock]` and
   `[[animation]]` blocks.
2. `<name>.camera.toml` — a camera preset, when "Include Camera" is on and the scene has a camera.
   The scene references it from `[camera]`.
3. One OBJ file per unique mesh, next to the scene.
4. `<name>.materials.toml` and a `textures/` folder - the materials of the exported meshes whose
   surface is Blender's OpenPBR Surface node, when "Export OpenPBR Materials" is on, with each map's
   sampling metadata (UV transform, wrap, filter, projection). The folder holds the textures as copies
   and, for a normal map in the DirectX convention, the OpenGL-convention copy `<stem>_opengl.<ext>` the
   library references ([DirectX normal maps](#directx-normal-maps)).
5. `<name>.materials.report.json` - what the export found about every material it looked at: which it
   exported, with which maps, how each of them samples its image, which of them it converted or wrote as
   an approximation, which it refused and why, which it skipped, and what it had to warn about
   ([OpenPBR materials](#openpbr-materials)).
A material whose surface is another shader (Principled BSDF, a node group, ...) is never converted:
it is not OpenPBR and may hold arbitrary node graphs. The exporter writes its *name*, and the
material itself is authored in TOML: by hand, with the MaterialX converter, or by giving the
material the OpenPBR node as its surface, which the exporter then writes
([OpenPBR materials](#openpbr-materials)).

### Install

Copy `tools/blender_to_aether/` and the sibling `tools/scene_to_aether/` into the Blender
add-ons folder and enable *Aether Scene Exporter*. The shared sibling supplies the import-neutral
formatting/default-material code. Or run headless from the repository:

```bash
blender --background --python-expr "import sys; sys.path.append('tools'); \
  import blender_to_aether as a; a.register(); \
  import bpy; bpy.ops.export.aether_scene(filepath='out/scene.scene.toml')"
```

### Export options

| Option | Default | Effect |
|--------|---------|--------|
| `selected_only` | off | Export only the selected objects |
| `flip_uv_v` | on | Convert Blender/USD bottom-left UVs to Aether's first-image-row-at-`v=0` convention; off preserves legacy Blender OBJ UVs. The texture transforms of the exported materials are written for the coordinates this option produces ([the V flip](#image-texture-nodes)) |
| `include_camera` | on | Write the camera preset |
| `include_lights` | on | Write a `[[light]]` per light object that Aether can carry; unsupported lights are reported in the warnings |
| `light_luminous_efficacy` | 1.0 | Lumens per radiant watt for every light; 1.0 writes Blender's numbers as the photometric values |
| `area_light_size` | `world` | `world`: data size × object world scale (what Blender's renderer draws); `data`: the size property unscaled |
| `source_meters_per_unit` | 1.0 | Unit conversion applied to the content's transforms (a USD stage's `metersPerUnit`); the power of point, spot and Normalize-on area lights is multiplied by its square |
| `material_libraries` | empty | Comma-separated material-library files to reference |
| `export_materials` | on | Write `<name>.materials.toml` from the materials whose surface is Blender's OpenPBR node, with each map's sampling metadata, copy their textures to `textures/` (a normal map in the DirectX convention as the flipped `<stem>_opengl.<ext>`, exact or refused), and write `<name>.materials.report.json` with the status, maps, their sampling metadata, conversions, approximations, warnings and refusals of every material looked at |
| `bake_opacity_micromaps` | off | Bake opacity micromaps with `tools/omm_bake.py` for groups whose resolved material has `map_geometry_opacity` and write `opacity_micromaps` into `[[mesh]]`. Exports material-group `g` lines so each group has its own `g.name`; scenes using them require `VK_KHR_opacity_micromap`. Opacity textures must be 8-bit non-indexed PNGs (other formats are skipped with a warning) |
| `bake_opacity_micromap_level` | 2 | Subdivision level for `bake_opacity_micromaps` (`0` to `6`) |
| `render_reference` | `presets/preview.render.toml` | Render preset the scene references |
| `tonemap_reference` | `presets/aces.tonemap.toml` | Tonemap preset the scene references |
| `camera_ev100` | 12.0 | `ev100` written to the camera preset |
| `skin_blend` | `lbs` | Blend mode written to every `[[skin]]` block: `lbs` or `dqs` |
| `samples_per_pixel` | 0 | Inline `[render]` key; 0 leaves it to the preset |
| `max_depth` | 0 | Inline `[render]` key; 0 leaves it to the preset |
| `working_color_space` | `omit` | Inline `[render]` key: `lin_rec709_scene`, `lin_rec2020_scene` or `omit` |
| `environment_map` | empty | Inline `[render]` key, written as given; empty leaves it to the preset |
| `environment_unit_nits` | 0 | Inline `[render]` key; 0 leaves it to the preset |
| `tonemapper` | `omit` | Inline `[tonemap]` key: `aces`, `agx`, `reinhard`, `hable` or `omit` |
| `post_tonemap_renderer` | `omit` | Inline `[post_tonemap]` key: `green_screen` or `omit` |
| `post_tonemap_reference` | empty | `[post_tonemap]` preset reference |
| `haze_density` | 0 | Inline `[haze] density`, in meters⁻¹. Written only together with `haze_height`; 0 leaves the section out |
| `haze_height` | 0 | Inline `[haze] height`, in meters. Written only together with `haze_density`; 0 leaves the section out |
| `meta_title` | empty | `[meta]` title; empty uses the export file name without its last suffix (`camera_orbit.scene.toml` gives `camera_orbit.scene`) |
| `meta_description` | empty | `[meta]` description |

Inline keys are written only when they are set, and they override the referenced preset. Warnings
are printed to the console (`Aether export: ...`) and reported in Blender.

### Hierarchy mapping

Every exported object becomes exactly one `[[node]]`. The exporter writes no flat `[[instance]]`
blocks; the parser compounds the node graph into its flat instance list itself.

- `id` is the Blender object name. `parent` is the Blender parent's name, written only when that
  parent is exported. With `selected_only`, an object whose parent is not exported becomes a root
  node that carries the world transform, so its placement is preserved.
- The transform is the local matrix relative to the Blender parent (`matrix_local`, which includes
  Blender's parent inverse; a parentless object uses its world matrix), converted from Blender's
  Z-up frame to Aether's Y-up frame (a −90° rotation about X) and decomposed into `translate`,
  `rotate` (quaternion `[qx, qy, qz, qw]`) and `scale`. The OBJ files hold the mesh vertices in the
  same Y-up frame, so the compounded node transforms reproduce the Blender world transforms.
- A quaternion transform cannot hold shear. When recomposing the decomposed parts does not
  reproduce the matrix, a warning is printed and the closest transform is exported. This happens
  for a re-rooted `selected_only` node whose world transform contains shear (a non-uniform parent
  scale combined with a child rotation).
- A negative (mirrored) scale round-trips exactly and is warned about. The mesh object gets a
  separate OBJ whose triangle corner order is reversed; its vertex normals and UVs stay unchanged,
  so the negative world transform restores outward winding and geometric normals agree with the
  inverse-transpose shading normals.
- A mesh object additionally binds `mesh` and, when it has materials, `material` or `materials`
  (below). An otherwise-unbound mesh receives `openpbr_default` and the exporter writes
  "openpbr_default.materials.toml", containing the explicit OpenPBR 1.1.2 defaults in Aether units.
  Objects without mesh data (empties, collection instances, lights, the scene camera)
  become grouping nodes; their children still parent to them.
- Objects that share one mesh datablock (Blender instancing) share one OBJ and one `[[mesh]]`;
  each object is a node that references the mesh. The first exported object that uses the datablock
  names the mesh. An object that carries modifiers of its own always gets its own OBJ, because its
  baked geometry differs. Opposite transform-determinant signs also cannot share an OBJ because
  only the mirrored one carries reversed winding.
- The OBJ file name, and with it the mesh name, is the object name reduced to letters, digits,
  `_`, `.` and `-`; a collision with an already used name gets a numeric suffix.
- Nodes are written parents first. The parser resolves parents by id regardless of the file order.

The OBJ export writes local geometry (the object's world transform is cleared for the export, then
restored), applies modifiers and triangulates, matching the importer's triangles-only rule. It carries
the UV layer Blender renders with, the active render one: Blender's own OBJ exporter writes the active
layer instead (measured on 5.4.0 Alpha), so the exporter makes the active render layer the active one for
the export and restores the selection afterwards. A mesh whose active and active render layers are the
same, the usual case, is written as before.

### Material bindings

Materials are bound by name.

- An object with one material slot (or none) writes `material = "<active material>"` when it has an
  active material.
- An object with more than one slot is exported with `usemtl` lines, so that its OBJ splits into one
  sub-mesh per material. Its node carries `material` (the active material, or the first slot) and
  `materials = { "<usemtl name>" = "<material name>", ... }`, one entry for each `usemtl` name
  present in the exported OBJ. A slot that no face uses writes no `usemtl` line and gets no entry,
  and its material is neither inspected nor written by the OpenPBR material export
  ([used slots](#openpbr-materials)).
  The sidecar `.mtl` file that Blender writes is deleted and its `mtllib` line is removed, because
  Aether never imports OBJ material definitions.

### OpenPBR materials

Blender 5.4 and newer ship the OpenPBR Surface node (`ShaderNodeBsdfOpenPBR`). Its sockets are the
OpenPBR inputs, so the exporter needs no table of its own: `tools/blender_to_aether/openpbr_materials.py`
reads the node that feeds a material's output — through reroute nodes — through the shared OpenPBR
table (`tools/scene_to_aether/openpbr.py`, pinned against the loader's keyword tables) and writes
every parameter with its OpenPBR name, in OpenPBR's unit. A length keeps its physical size: Blender
measures `transmission_depth` and `subsurface_radius` in scene units and the thin film in
micrometers, and the export writes centimeters and micrometers. One deviation of Blender's node is
carried, not corrected: its `subsurface_radius` default of 1 is one scene unit where OpenPBR's 1 is
one centimeter, so the exported value is what Blender renders.

**Factor sub-sockets.** Blender 5.4.0 Alpha (`c90c5498ec8d`) attaches no texture to an OpenPBR socket:
`NodeSocketFloatFactor` is the class of the float inputs and exposes only the generic socket RNA,
`NodeSocketColorFactor` does not exist, and a texture reaches an input through the node graph alone.
The exporter probes `bpy.types` and every socket's RNA for `texture`, `texture_scale`,
`texture_rotation`, `texture_translation`, `texture_mapping`, `uv_map`, `interpolation`, `extension`
and `projection` (`factor_socket_classes`, `socket_texture_properties`); a build that gives a socket
one of them is reported per socket as not read yet, never ignored. The test script prints the probe's
result.

What is exact, and is therefore exported:

- an unlinked socket: its value;
- `geometry_opacity` from the Alpha output of an image; a color input from its Color output;
- `geometry_normal` and `geometry_coat_normal` from the Color output through a tangent-space
  Normal Map node of strength 1 that names no UV layer, in either convention: in the OpenGL
  convention (the default) the image file is copied as it is; in the DirectX convention the exporter
  writes the image again with its green channel flipped
  ([DirectX normal maps](#directx-normal-maps)). Its `base` (Original or Displaced, Displaced by
  default) is accepted in both positions: it only picks the normal the map is applied to when a
  Displacement graph has moved it, and without such a graph the two positions give the same normal;
- a float input from the Red output of a Separate Color node fed by an image;
- `emission_luminance` from that Red output directly, or through one Multiply node with a
  constant: the map times the material's scale;
- `specular_roughness` from Green and `base_metalness` from Blue of one image: the packed `map_orm`
  (the two Image Texture nodes have to sample the image alike).

#### Image Texture nodes

How an Image Texture node samples its image is the sampling metadata of its map in the format
([Texture metadata](../README.md#texture-metadata)): the keys `<map>_uv_scale`, `<map>_uv_rotation`,
`<map>_uv_translation`, `<map>_wrap_u`, `<map>_wrap_v`, `<map>_filter` and `<map>_projection`, written
after the map and its color space - only those that differ from the defaults, so a node at its defaults
writes none and its library is unchanged.

**Transform.** The node's own `texture_mapping` (translation, rotation, scale) and the Mapping nodes
before it (type Point, constant Location, Rotation and Scale; reroutes are followed; a muted node is the
identity) are folded into one `uv_scale` / `uv_rotation` / `uv_translation` triple. Blender applies the
Mapping node nearest the coordinates first and the node's own mapping last, each one as
`p' = translation + Rot(rotation) * (scale * p)` - the scale per axis, then the rotation about the view
axis, counter-clockwise, then the translation (read from Blender's source: Cycles' `svm_mapping` and
`TextureMapping::compute_transform`, EEVEE's `mapping_point` and the matrix of
`BKE_texture_mapping_init`; Blender 5.4 has no CPU path that evaluates a shader node, so a render-free
probe cannot measure it). Two stages fold exactly when the later one scales uniformly or the earlier one
does not rotate; any other non-uniform scale after a rotation shears the coordinates, which the triple
cannot hold, and is refused naming the rotation and the scale. A rotation about X or Y is refused too
(Aether rotates about the view axis alone); the z of a scale or translation never reaches a flat lookup
and is not exported.

**The V flip.** The exporter flips `v = 1 - v` when it writes the OBJ (`flip_uv_v`), and the engine
samples the first image row at `v = 0` where Blender samples it at `v = 1`: the texel Blender looks up
at `q` is `q' = (q.x, 1 - q.y)` in the OBJ's coordinates. A transform authored in Blender's UV space is
therefore converted into the OBJ's coordinates - the Blender transform conjugated by the flip - which is,
for the Blender transform scale `(sx, sy)`, rotation `theta`, translation `(tx, ty)`:

```text
uv_scale        = [sx, sy]
uv_rotation     = -theta                                  (degrees)
uv_translation  = [tx - sy * sin(theta), 1 - ty - sy * cos(theta)]
```

A rotation about the origin thus becomes a rotation about the flipped origin plus a translation. With
`flip_uv_v` off the OBJ keeps Blender's V and the transform is written unchanged. The conversion is its
own inverse (`build_node` uses it the other way round). The test script proves it point for point with
`mathutils` - Blender's own Euler and matrix code - as the oracle for Blender's side: for ten transforms
on a grid of 81 UV coordinates, Blender's lookup and Aether's formula on the flipped coordinate land on
the same texel within 1e-6, the rotation left unconverted does not, and a folded pair of stages equals
the two stages applied in turn.

**Wrap and filter.** `extension` is written to both `wrap_u` and `wrap_v` (this build has one extension
for both axes, measured on its RNA): REPEAT is `repeat`, the default, no key; EXTEND is `clamp`; CLIP is
`border`; MIRROR is `mirror`. `interpolation` Linear is `linear`, the default, no key; Closest is
`nearest`. **Two approximations, said so:** Cubic and Smart are exported as `filter = "linear"` - Aether
has a bilinear and a nearest filter and no cubic one - and reported as an approximation on the console
(`Aether export: material '<name>': <map>: approximation: the Image Texture node ... interpolates with
'Cubic' ...`) and in the report (`approximations` on the texture and on the material).

**Projection.** `projection` Flat with the vector from `Texture Coordinate.UV` - or from a UV Map node
that names no layer, or names the active render layer of every mesh that uses the material, which is the
layer the OBJ carries - is the `uv` projection, the default: no key. Box, Sphere and Tube with the vector
from `Texture Coordinate.Object` are `box`, `sphere` and `tube`, **exported exactly**: Aether's
projections are Blender's, the Cycles kernel of build `c90c5498ec8d` (`svm_node_tex_image_mapping` and
`svm_node_tex_image_box` in Cycles' kernel svm/image.h, `map_to_sphere` / `map_to_tube` in Cycles'
util/math_float3.h; EEVEE's `gpu_shader_material_tex_image.bsl.hh` has the same formulas), evaluated by
the engine in the object
space of the instance, in its Y-up axes - Blender `(x, y, z)` is Aether `(x, z, -y)`, the conversion the
mesh export makes - with the V flip every image lookup goes through (Aether README,
[Texture metadata](../README.md#texture-metadata)). Box picks one of the three axis planes by the
object-space normal at the node's default `projection_blend` of 0 and mirrors u on the sides the normal
faces away from; sphere and tube take the direction from the object-space point `(0.5, 0.5, 0.5)` after
Blender's `texco_remap_square`. The exporter converts nothing, because the engine evaluates in object
space. The oracle is a Blender CPU render (Blender 5.4.0 Alpha, Cycles, a unit cube with a 4x4 cell image
under each projection, 128 probe points); the engine's shader function must land on the texel Blender
rendered at every probe (Harmonia's texture_coordinates_oracle.py and its GPU test).

**Refused, naming the node, the image and the setting:** a transform that is not a triple about the view
axis (a Mapping node of another type, one that takes its Location, Rotation or Scale from the graph or
has nothing at its Vector input, a rotation about X or Y, a non-uniform scale after a rotation); a
transform together with a box, sphere or tube projection (Blender transforms the vector before it
projects it, Aether the projected coordinates); a `projection_blend` other than 0 (0 is Blender's default,
the hard switch between the planes; a blend mixes the colors of the three planes, which is not a
texture-coordinate lookup and has no Aether key); the parts of
`texture_mapping` Aether has no key for - its vector type, projection, axes and clamp; `color_mapping`
(ramp, brightness/contrast/saturation, blend); an `image_user` that names a `layer_name` or `pass_name`
of a multilayer image; a vector from any other source - another output of Texture Coordinate (Generated,
Normal, Camera, Window, Reflection, or Object on a flat projection), a Texture Coordinate node bound to
another object or reading the instancer's parent, a node that computes a vector, a UV Map node naming a
layer the OBJ does not carry (it names the layer and the one carried). Not read, because a still image
is loaded by its literal file name whatever they say (measured on 5.4.0 Alpha: a `FILE` image whose
path holds `####` does not resolve a frame): the image user's frame, offset, cyclic and auto-refresh
settings - sequences and movies are refused as sources anyway.

**Color spaces.** Aether reads every map but those of the color inputs as raw numbers (`data`, the
shared table's `default_colorspace`); `map_orm` is data too. Such a data map must come from an image
whose color space is Non-Color: an sRGB or linear-color image on a data map is refused, naming the
map and the image. A color map keeps its image's color space (`sRGB`, `Non-Color`, `Linear
Rec.709`, `Linear Rec.2020`, `ACEScg`); any other color space is refused.

**Maps of lengths.** `transmission_depth`, `subsurface_radius` and `thin_film_thickness` have `map_*`
keys, but Blender measures their sockets in scene units and converts no texture, while Aether reads
the map in OpenPBR's unit. Such a map is exported only from a scene whose unit is that length's unit
(a centimeter scene for the two distances); otherwise it is refused, naming the scene's unit scale.

Anything else stops the export before the scene and the library are written: the error names every
material and the node that has no exact equivalent - a vector from another coordinate system, a texture
transform that is not a triple about the view axis, a color plugged straight into a float socket (Blender
takes its luminance, an Aether map reads the red channel), a channel other than red, a math node, a Normal
Map strength other than 1 or a Normal Map node in another space, a DirectX normal map Blender's writer
does not write back exactly (a 16-bit PNG in 5.4.0 Alpha, [DirectX normal maps](#directx-normal-maps)),
a map of `geometry_thin_walled`. Nothing is approximated silently: what is written although it is not
exact - a cubic filter as linear - is reported
([Image Texture nodes](#image-texture-nodes)). Textures that materials before the refusing one had
already copied stay in `textures/`.

**Tangent maps are a known limitation.** Blender's `Geometry Tangent` and `Geometry Coat Tangent` are
vectors per shading point; Aether's `map_geometry_tangent` and `map_geometry_coat_tangent` are tangent
maps, directions in the plane of the texture coordinates. There is no conversion between the two, so
anything that feeds these sockets (an image, a Tangent node) is refused with a message that says so.

**Material state is reported, never dropped.** The exporter also reads the material settings that are
no OpenPBR input. DITHERED opacity (the default; Aether resolves `geometry_opacity` stochastically
too), no backface culling and the `BUMP` displacement method pass silently. What Aether cannot
represent is exported the way Aether renders it and reported as a warning on the console
(`Aether export: material '<name>': ...`) and in the report: `surface_render_method = BLENDED`;
`blend_method = CLIP` with its `alpha_threshold` (in 5.4 the value follows the render method, so it
is not reachable there); `use_backface_culling` and its shadow variant; a `displacement_method` other
than Bump together with a linked Displacement output; `use_thickness_from_shadow` with its
`thickness_mode`; a non-zero `refraction_depth`. A linked `Volume`, `Displacement` or `Thickness`
output of the Material Output is a warning too (Aether has no such graph) and is listed under
`ignored_outputs`.

**Description and tags.** A material's custom properties `description` (string) and `tags` (a
comma-separated string or a list) become the `description` and `tags` of its material table, at its head,
and are listed in the report. The library is written by the shared writer
(`scene_to_aether.openpbr.write_material_library`), which validates every table including these two keys;
the exporter has no writer of its own, and the test pins the operator's file byte for byte to the shared
writer's.

**Used slots and reroutes.** Only the slots that faces use are inspected and exported, read from the
evaluated mesh the OBJ is written from and through the object (an object-linked slot counts with its
own material). A slot no face uses is neither bound nor written, and a broken graph on it does not
stop the export; a broken graph on a used slot does. A face whose slot is empty or out of range is
unbound and bound to `openpbr_default` as before. The OpenPBR node is found behind reroute nodes
between it and the Material Output; another shader behind reroutes is skipped as before.

**The materials report.** `<name>.materials.report.json` is written next to the scene whenever the
export looked at a material - also when it then stopped, so the refusals are in the file (the scene
and the library are not written then; textures that materials before the refusing one had copied
stay in `textures/`), and also when no library came out of it. It is
written with sorted keys; the same scene gives the same file. The glTF converter writes a report of
the same name next to its own library; this one is the Blender exporter's, with its own content:

```json
{
  "blender": "5.4.0 Alpha (c90c5498ec8d)",
  "generator": "blender_to_aether/1.8.0",
  "library": null,
  "material_model": "OpenPBR Surface 1.1.2",
  "materials": [
    {
      "description": "Blue paint",
      "name": "Paint",
      "node": "OpenPBR BSDF",
      "node_type": "ShaderNodeBsdfOpenPBR",
      "status": "exported",
      "tags": [
        "hero",
        "blue"
      ],
      "textures": [
        {
          "approximations": [
            "the Image Texture node 'Image Texture' of image 'albedo.png' interpolates with 'Cubic': Aether filters linearly or takes the nearest texel and has no cubic filter; the map is exported with filter = 'linear', an approximation (a cubic or a smart filter is softer than a bilinear one)"
          ],
          "colorspace": "data",
          "image": "albedo.png",
          "map": "map_base_color",
          "metadata": {
            "filter": "linear",
            "uv_rotation": -90.00000250447816,
            "uv_translation": [
              -0.999999999999999,
              1.00000004371139
            ]
          },
          "path": "textures/albedo.png",
          "source": "C:/scene/src/albedo.png"
        },
        {
          "colorspace": "data",
          "conversion": {
            "reason": "the Normal Map node 'Normal Map' reads the image in the DirectX convention, with the green channel pointing down; Aether reads a normal map in the OpenGL convention, so the green channel was flipped (g' = 1 - g) and red, blue and alpha kept",
            "source": "C:/scene/src/normal_dx.png",
            "target": "textures/normal_dx_opengl.png"
          },
          "image": "normal_dx.png",
          "map": "map_geometry_normal",
          "path": "textures/normal_dx_opengl.png",
          "source": "C:/scene/src/normal_dx.png"
        }
      ]
    },
    {
      "name": "Supplied",
      "node": "Principled BSDF",
      "node_type": "ShaderNodeBsdfPrincipled",
      "status": "skipped-non-openpbr"
    },
    {
      "name": "Broken",
      "node": "OpenPBR BSDF",
      "node_type": "ShaderNodeBsdfOpenPBR",
      "refused": [
        "the Mapping node 'Mapping' rotates by (0.5235987901687622, 0, 0) radians: Aether rotates the texture coordinates about the view axis alone"
      ],
      "status": "refused"
    }
  ],
  "scene": "demo.scene.toml"
}
```

(The scene of the example stopped at `Broken`, so no library was written.) `status` is `exported`,
`refused` (the graph has no exact equivalent; `refused` holds the message) or `skipped-non-openpbr`
(another shader, or nothing, feeds the surface; `node` and `node_type` name it). An exported material
lists its `textures` - the `map` key, the Blender `image`, its `source` file (or `packed` /
`generated`), the `path` written and the color space; a texture whose written file is not the image's
own carries its `conversion` with the `source`, the `target` and the `reason` (the OpenGL-convention
copy of a DirectX normal map, [above](#directx-normal-maps)); one whose node sets a sampling key carries
its `metadata` - the same `<map>_` keys the library holds, without the map, in the library's order
([Image Texture nodes](#image-texture-nodes)) - and, when one of them is not exact, its `approximations`,
one sentence each, which are the material's console lines of that export without their
`material '<name>': <map>: approximation:` head; `warnings`, `ignored_outputs`, `description` and `tags`
are present when there are any. `library` names the library only when it was written.

`build_node` is the other direction, for tools that show an Aether material in Blender: it builds the
node and its textures from a parameter table, with each map's sampling metadata - the wrap mode and the
filter on the Image Texture node, the UV transform through a Mapping node in Blender's UV space (the
inverse of the export's conversion). Aether numbers the rows of an image from `v = 0` and Blender from
`v = 1`; the default `flip_v=True` flips V through a Mapping node after the transform, which is right
for a mesh imported from an Aether OBJ as it is; `flip_v=False` is for a mesh this add-on exported, whose
OBJ already carries the flipped V. A `box`, `sphere` or `tube` projection is shown as the node's own
projection of `Texture Coordinate.Object`, without a transform or the V flip (the projection carries the
V convention), and reads back; a projection together with a UV transform cannot be shown - Blender
transforms the vector before it projects it, Aether the projected coordinates - and two wrap modes
cannot either, Blender having one extension for both axes; both are refused, naming the key. A tangent
map (`map_geometry_tangent`,
`map_geometry_coat_tangent`) has no counterpart in the node and is refused.
#### DirectX normal maps

Aether and Harmonia read a tangent-space normal map in the OpenGL convention, with the green channel
pointing up; a Normal Map node set to `convention = 'DIRECTX'` reads its image with the green channel
pointing down. The exporter does not refuse such a map: it copies the image with the green channel
flipped (`g' = 1 - g`; `255 - g` for an 8-bit image) into `textures/<stem>_opengl.<ext>` next to the
copied textures - an image `normal_dx.png` becomes `normal_dx_opengl.png` in that folder - and the
library references that file. Red, blue and alpha are not touched, and the source file and Blender's
image stay as they are. The file is written through Blender's image writer in the image's own format
where that keeps the pixels: an 8-bit image as an 8-bit PNG (whatever its file is - the decoded bytes
are the image), a 32-bit float EXR as a 32-bit float EXR, a half-float EXR as a 32-bit float EXR
(every value kept, the file twice the size).

The conversion is **exact or refused**: the exporter reads the written file back and compares it with
the source at the precision of the data (the steps of an 8- or 16-bit image, the halves of a
half-float file, the floats of a float file); when they differ, the file is removed and the export
stops with a message that names the image and its format. Measured on Blender 5.4.0 Alpha
(`c90c5498ec8d`), that is the case for a **16-bit PNG**: Blender loads it as a float buffer and its
PNG writer does not write that buffer back exactly (other values even when the image is only loaded
and saved), so a 16-bit PNG normal map in the DirectX convention is refused - flip it with an image
tool and set the node to OpenGL. The test script measures the writer first and expects the conversion
or the refusal accordingly.

Every converted map is one console line (`Aether export: material '<name>': map_geometry_normal: the
image '<image>' is read in the DirectX convention by the Normal Map node '<node>'; its green channel
was flipped into textures/<stem>_opengl.<ext>, the OpenGL convention Aether reads`) and a
`conversion` record on its texture in the materials report ([above](#openpbr-materials)). A file of
the target's name that already holds the conversion is reused; one with other pixels is refused, not
overwritten. A DirectX map cannot be exported with textures referenced in place
(`copy_textures=False`): there is nowhere to write the flipped file, which is refused, naming the node
and the image.

### Animation export

Objects whose active action animates `location`, `rotation_quaternion`, `rotation_euler` or `scale`
additionally get `[[animation]]` tracks. Keys are exported one to one; the exporter never samples
or bakes.

- **Targets** are `nodes/<object name>/translation`, `.../rotation` and `.../scale`, or a single
  component of one of them (`.../<parameter>/<component>`). Tracks are written in the order
  translation, rotation, scale per object, after the `[[node]]` blocks.
- **Frames become seconds.** Blender's rate is `render.fps` frames per `render.fps_base` seconds, so
  a key's time is `frame * fps_base / fps`. The rate is written as the scene's animation clock
  (`[animation_clock] fps`), so Aether tick N is Blender frame N. A non-positive frame rate falls
  back to 24 fps with a warning.
- **Axes** are converted like the static node transforms: a translation key `(x, y, z)` becomes
  `(x, z, -y)`, a scale key becomes `(x, z, y)`, and a rotation key is converted by the same −90°
  rotation about X. The conversion is the same for every key, so it distributes over the animation
  exactly as over the node graph.
- **Interpolation.** The Blender key modes `CONSTANT`, `LINEAR` and `BEZIER` become `step`,
  `linear` and `cubic_spline`. When the per-key modes change along a curve, the curve is split into
  consecutive same-mode tracks on the same target. The Aether evaluator lets the track declared last
  for a target win at every time, and the split tracks share their boundary key, so the
  concatenation reproduces the curve exactly. The Blender easing modes (`SINE` … `BOUNCE`) have no
  equivalent: they are exported as `cubic_spline` with handle-derived tangents (exact keys,
  approximated in-between motion) and a warning.
- **Tangents.** A Blender Bézier segment becomes a Hermite curve: with `dt` the segment duration in
  seconds, the outgoing tangent of a key is `3 * (handle_right.y - co.y) / dt` and the incoming
  tangent `3 * (co.y - handle_left.y) / dt`, in value per second. Key values are always exact; the
  curve between them uses the uniform parameterization that glTF exporters use, which is exact
  when the handle x-distances are proportional to the segment.
- **Component curves that share their key frames** (the usual block-keyed case) become one vector
  track per same-mode run. A component without a curve contributes its static value. If such
  curves disagree on the per-key mode, the mode runs follow the lowest-index channel and a warning
  names the deviation.
- **Component curves keyed on different frames** become per-component scalar tracks on the
  component targets, one track per same-mode run of that component's own curve, with no
  resampling. A property is never written as a mixture of vector and component tracks.
  - `location` channels (x, y, z) drive the x, z and y components of `translation`, with the
    same swizzle as the values (Blender Y is negated into Aether Z, for values and tangents
    alike). `scale` channels drive the x, z and y components of `scale`.
  - `rotation_quaternion` channels (w, x, y, z) drive the w, x, y and z components of
    `rotation`. A quaternion component cannot be converted on its own, so a key's value is the
    converted component of the normalized Blender pose at that frame: the keyed channel contributes
    its key value and every other channel the value Blender shows there (its curve evaluated, or
    its static value). The tangents are one-sided differences of that value. Aether normalizes the
    whole quaternion after each component write, so the keys reconstruct the pose exactly whenever
    the other components stand at their Blender values.
  - A component without a curve gets no track; the node's static transform stands for it.
- **Rotation modes.** Only the curves that match the object's `rotation_mode` drive the pose.
  `QUATERNION` uses the `rotation_quaternion` channels. An Euler mode converts its `rotation_euler`
  keys to quaternion keys at the union of the three curves' key frames, without resampling; at a
  foreign frame a channel contributes the value Blender shows there. Between keys, Blender blends
  Euler angles component-wise while Aether interpolates quaternions, so key poses are exact and the
  in-between motion differs slightly. Curves of the other rotation mode do not drive the pose and
  are not exported, with a warning.
- **Single-key properties** become one constant `linear` track. Outside a track's key range both
  Blender and Aether hold the end key.
- **Not exported:** F-curve modifiers, NLA tracks, layers of an action beyond the first, drivers and
  channels other than the node transform. NLA tracks and additional layers produce a warning; the
  others are left out silently. A curve without keys or with invalid key times is skipped with a
  warning.

### Deformation export: skinning and morph targets

An object that carries an armature modifier and/or shape keys additionally gets the deformation
blocks.

- **Bones become nodes.** Every bone becomes a node with the id `<armature>::<bone>`. Root bones are
  children of the armature object's node; other bones are children of their parent bone. A bone
  node's transform is its rest transform in armature space, relative to its parent, converted to
  the Y-up frame, so the compounded node transforms reproduce the Blender rest pose.
- **`[[skin]]`** binds the meshed object: `node` is the object name, `joints` lists the bone ids in
  Blender's bone order, `inverse_bind` holds for each joint the inverse of its world rest
  transform in the Aether frame (16 row-major numbers), and `bone_indices` / `bone_weights` hold
  the four strongest influences per vertex. Vertex groups are matched to bones by name; a vertex
  group without a bone of the same name is skipped with a warning. `blend` is the export option
  `skin_blend`. Dual-quaternion skinning is rigid by design and drops scale and shear.
- **`[[morph]]`** blocks, one per shape key except the basis: `mesh`, `name` (a `/` in the key name
  is replaced, with a warning), `weight` (the key's value at export time) and `deltas`, the
  per-vertex offset from the basis key in the Y-up frame. Shape-key value curves become
  `morphs/<mesh>/<name>` tracks through the same key-for-key conversion as node tracks.

The armature object belongs in the export together with the skinned mesh: the root bones are
children of the armature's node and the inverse bind matrices are world-space. A mesh whose
modifiers include an armature is exported with its own OBJ, so its rows never mix with those of
another object.

**Import-order contract.** Aether's `ObjImporter` merges face corners with equal (position,
normal, texture coordinate) values, so a quad made of two triangles is imported as 4 vertices, not
6 corners. The exporter re-reads the OBJ file it has just written and expands every per-vertex row
in exactly that deduplicated order: per sub-mesh (`o`, `g` and `usemtl` boundaries, first occurrence
wins), with the numbers rounded to single precision as the importer sees them. This is what makes
`aether::validateSkinVertexCounts` and `aether::validateMorphVertexCounts` pass at load time.
`tests/test_blender_roundtrip.cpp` checks this contract against the committed `skinned` and
`skinned_dqs` fixtures, including a 6-versus-4 negative control.

**Texture coordinates.** With `flip_uv_v` on (the default), the exporter converts Blender/USD's
bottom-left image origin to Aether's convention, where the first image-file row is at `v = 0`.
The U coordinate is unchanged. Disable the option only for a Blender mesh whose UVs were authored
pre-flipped. Native OBJ assets bypass this conversion and keep their stored coordinates, so the
established OBJ path is unaffected.

### Pose-bone animation

Curves on `pose.bones["<bone>"].location`, `.rotation_euler`, `.rotation_quaternion` and `.scale` —
the skeletal animation itself — become whole-parameter tracks on the `<armature>::<bone>` nodes.
Each key composes the pose value onto the bone's rest transform:

- translation: `t_rest + R_rest * swizzle(t_pose)`
- rotation: `q_rest * conjugate(q_pose)`
- scale: `s_rest * swizzle(s_pose)`

These maps are linear per channel group, and a left multiplication by a fixed quaternion commutes
with slerp and with the Hermite basis, so Aether's interpolation reproduces `rest * interpolated
pose` exactly. Within a parameter group, all keyed components must share their key frames and
per-key modes; an unkeyed component contributes its saved pose value. Otherwise the group is
skipped with a warning: keys stay one to one, nothing is sampled. Pose tracks are written only when
a skinned mesh of the export references the armature, because only then do the bone nodes exist.

`tests/test_blender_roundtrip.cpp` compares the exported pose tracks against vertex positions that
Blender itself evaluated (see the `skinned_pose` test scene).

### Camera

The camera preset holds `translate`, `rotate`, `vertical_field_of_view` (the camera's vertical
angle in degrees) and `ev100` (the export option). The FOV follows Blender's `sensor_fit` and the
render frame aspect (pixel aspects included): horizontal fit derives vertical FOV from `angle_x`,
vertical fit keeps `angle_y`, and Auto chooses horizontal for landscape/square frames and vertical
for portrait frames. It does not blindly copy `angle_y` for a horizontal-fit camera. When the camera
object is part of the export, the preset also holds `node = "<camera object>"`, and the renderers
place the camera from that node's evaluated transform at every animation tick; the static transform
is the load-time fallback. A `selected_only` export without the camera writes the static transform only.

Two rules keep the aim correct:

- **A camera node's transform is rotated, not conjugated.** Every other node's local matrix is
  converted as `CONV * local * CONV⁻¹` (`CONV` is the −90° rotation about X). A camera's local
  matrix is written as `CONV * local` instead. A camera's payload is its optical axis: the
  conjugation would swizzle the local axes too (local −Z would land on −Y), while the renderers
  read the view direction as `forward = rotation * (0, 0, -1)`. With the rotated form the
  compounded camera transform comes out as `CONV * R` (same position, correct aim). The
  `camera_orbit` fixture pins this: the camera at position (0, 2, 6) looks at the origin at ticks
  0 and 58.
- **Camera rotation keys take the same rotated form**, so a directly animated camera stays aimed
  as well. A camera parented to another camera is not supported.

The renderer flag `--frame N` sets the tick at which playback or capture starts.

### Lights

Every Blender light object still becomes its meshless `[[node]]`, as before. With `include_lights` it
also becomes a `[[light]]` with its **world** placement at the current frame, in the static camera
block's form (`CONV * matrix_world`), so the light's local −Z is the emission axis in Aether exactly
as in Blender. A scene without lights writes no `[[light]]` and gives the same bytes with
`include_lights` on and off. The seven committed light-free fixtures were last exported by
`blender_to_aether` 1.6.0, the version their `[meta] generator` records; the add-on writes its own
version there ([Scene-level output](#scene-level-output)) and has changed what an export holds since,
so the current add-on does not regenerate them byte for byte.

| Blender light | Aether `type` | `unit` | Type-specific keys |
|---------------|---------------|--------|--------------------|
| Point | `point` | `lumen` | – |
| Spot | `spot` | `lumen` | `outer_angle` = `spot_size / 2`, `inner_angle` (below) |
| Area, shape Rectangle or Square | `rect` | `nit` | `half_extents` = half the world size |
| Sun | `directional` | `lux` | – |

`color` is Blender's light color unchanged and `color_space` is `lin_rec709_scene`: a Blender light
color is scene-linear, and the scene-linear role of the active OCIO config of Blender 5.3 is Linear
Rec.709. This is the material convention of the format (linear Rec.709 unless declared otherwise);
no display transform is ever applied.

#### What Blender defines

Established from the source of Blender 5.3 (the RNA of the installed build; the light
synchronization and the spot and area light kernels of Cycles) and measured on the installed build
with Cycles on the CPU. The measurements are tiny linear renders: the light seen directly for its
size and radiance, a white Lambertian plane for an irradiance, and the ratio of two spot renders for
the cone.

| Quantity | Definition | Measured |
|----------|------------|----------|
| power | `energy * 2^exposure` | 500 W at +1 EV give the same irradiance as 1000 W |
| point, spot | radiant flux Φ into the full sphere, `I = Φ / 4π`. A spot's energy is what it would emit without its cone | 1000 W at 2 m: 19.8936 W/m², expected 19.8944 |
| area, size | data size × the object's world scale, axis by axis (Cycles: extent = transform column × size) | 2 × 1 m at object scale (2, 2, 2) is 4 × 2 m |
| area, Normalize on | radiance `Φ / (π A)`, flux `Φ` | 1500 W over 2 × 1 m: 238.73; over 4 × 2 m: 59.68 |
| area, Normalize off | radiance `Φ / π`, flux `Φ A` | 477.46 at either size |
| sun | an irradiance `E` | 100 → 100.0 |
| spot cone | a smoothstep of `(cos θ − cos(spot_size / 2)) * spot_smooth` with `spot_smooth = 1 / ((1 − cos(spot_size / 2)) * blend)`: zero at `spot_size / 2`, full from `cos θ = 1 − (1 − blend)(1 − cos(spot_size / 2))` | 60° with blend 0.25: edges at 25.99° and 30.01°, the formula gives 25.91° and 30°: within one pixel |

#### Power conversion

Aether lights are photometric and Blender's watt is radiant. The exporter writes

| Type | Normalize | Aether writes | Flux it stands for |
|------|-----------|---------------|--------------------|
| point, spot | – | `lumen = efficacy * Φ * s²` | the same |
| rect | on | `nit = efficacy * Φ * s² / (π A)` | `efficacy * Φ * s²` |
| rect | off | `nit = efficacy * Φ / π` | `efficacy * Φ * A` |
| directional | – | `lux = efficacy * E` | – |

with `A` the world area of the rectangle and the two factors below. A light with Normalize on keeps
its total flux when its object scale is folded into its size: only the radiance changes, with the
area. A light with Normalize off keeps its radiance and its flux follows the area, by the area ratio.

#### The two factors, neither applied by default

**`light_luminous_efficacy`** (`efficacy`, default 1.0) is the luminous flux in lumens per radiant
watt. Blender's watt carries no photometric calibration: the manual tells the user to set the
brightness with the film exposure, and it gives only indicative values (a 1000 lm bulb at 2.9 W, a
clear sky at 1000 W/m²). The default therefore applies no factor and writes Blender's own numbers as
the photometric values. That is also the numeric identity Blender's USD importer assumes for area
lights. For a light whose spectrum is known, the option takes its luminous efficacy: 683 lm/W is the
monochromatic maximum at 555 nm, a white lamp is roughly 300 to 380.

A Blender-native scene renders in Blender at film exposure 0 with the numbers as they are. The same
numbers as photometric values correspond, through Harmonia's camera exposure `1 / (1.2 * 2^EV100)`,
to EV100 = log2(efficacy / 1.2): −0.26 at the default, 9.15 at 683.

**`source_meters_per_unit`** (`s`, default 1.0) is the unit conversion that was applied to the
transforms of the content while its light powers stayed as authored. The power of point, spot and
Normalize-on area lights is multiplied by `s²`.

*Why the square.* Take a scene and rescale it uniformly by `s`: every length, the sizes of its area
lights included. The irradiance of a point light is `Φ / (4π d²)`; with the distance scaled to
`s d`, only `Φ s²` leaves it unchanged. A Normalize-on area light has the radiance `Φ / (π A)`; with
the area scaled to `s² A`, only `Φ s²` leaves the radiance, and with it every irradiance, unchanged.
A light given by a radiance (Normalize off) or by an irradiance (sun) needs no factor: its flux
already scales with its area. `tools/test_blender_lights.py` checks the law numerically for
`s` = 1, 0.01, 0.5 and 2, together with its negative control: without the factor the scene rescaled
by 0.01 has 10⁴ times the irradiance.

The factor belongs to a unit conversion of the *geometry*. A Blender file whose content is simply
authored in centimeters, geometry and lights alike, is one consistent scene: it exports unchanged,
because Aether treats one unit as one meter exactly as Blender does.

#### Area light size

**`area_light_size`** selects the size of an exported area light: `world` (the default) is the data
size scaled by the object's world scale, axis by axis, which is what Blender's renderer draws;
`data` is the size property unscaled. A parent's scale counts, as it does in Blender. A light whose
world transform shears it is a parallelogram; it is reported and exported as a rectangle with the
axis lengths. A zero-scale axis leaves no orientation and the light is not exported.

#### Spot cone

`outer_angle` is `spot_size / 2`: `spot_size` is the beam's angular diameter, and Blender's
attenuation reaches zero at that cone. `inner_angle` is where its smoothstep reaches full strength,
`acos(1 − (1 − blend)(1 − cos(outer)))`. Blend 0 is a hard edge (inner = outer), blend 1 is full
strength on the axis only. The edges are Blender's; the falloff between them is not: Aether's is
linear in the cosine of the angle, Blender's a smoothstep.

#### What is reported and not exported

A light is never dropped silently; each of these prints `Aether export: <name>: ...` and writes no
`[[light]]`:

- a power (energy × 2^exposure) that is 0, negative or not finite;
- an area light with shape Disk or Ellipse, or with a spread below 180°;
- a color with a non-finite component;
- a world transform with a zero-scale axis.

A light is reported in the same way and still exported when it has a point or spot radius (Aether has
ideal points) or a color temperature (the light exports with its plain color).

#### Lights imported from USD

The USD stage is not read by this exporter. For content that came through Blender's USD importer,
these facts were checked on the installed Blender 5.3 (its USD light reader, usd_reader_light.cc):

- `energy = intensity * π` for point, spot and area lights and `intensity * 4` for a distant light
  (the source comments the latter as *unclear why, but approximately matches Karma*).
- USD `exposure` is kept, in Blender's separate `exposure` property of the light; the exporter
  applies it as the factor `2^exposure`. `color` is copied.
- A USD cone half angle becomes `spot_size = 2 * angle`, the cone softness becomes `spot_blend`.
- With `apply_unit_conversion_scale` on, the stage's `metersPerUnit` becomes a scale on the root
  transforms. The imported scene is then in meters through `matrix_world`, and Cycles scales every
  area light by its object's world transform, so the lights have their USD size.

The conversion is faithful to the stage's geometry and to the size of its lights, and to one power
rule: USD's Normalize-on `intensity` is a total power, and Blender's importer keeps it as the light's
total power. What it does not do is follow the unit conversion of the geometry with that power. A
Normalize-on RectLight of intensity `I` and exposure `e` has, by USD's own rule, the luminance
`I * 2^e / world area`, in the units of the stage. In Blender the area shrank by `metersPerUnit²`
while the power did not, which raises every irradiance by `1 / metersPerUnit²`: this is the law of
`source_meters_per_unit`, and the reason a Cycles render of such an import is over-lit. For
`mainLamp_spill_AL` of the OpenPBR Shader Playground stage (intensity 1500, exposure 2.6, local
scale 6.1585 under a root scale of 0.01):

| | world size | luminance |
|---|---|---|
| USD's rule, in the stage's units | 12.3 × 12.3 | 1500 · 2^2.6 / 151.7 = 59.94 |
| Blender, and the exporter at the default `s` = 1 | 0.123 × 0.123 m | 599,420 |
| the exporter with `source_meters_per_unit = 0.01` | 0.123 × 0.123 m | 59.94 |

The last line is the stage's own lighting in meters. For that stage the export options are
`source_meters_per_unit = 0.01` and the default efficacy; with USD's camera exposure kept (EV100 0)
the exported numbers are USD's numbers. A normalized USD SphereLight still needs the scene's
unit-conversion scale on its far-field intensity. USD defines `intensity` as base luminance and
Normalize divides it by the sphere's surface area `4πr²`; the far-field luminous intensity is its
luminance times projected area `πr²`, hence USD intensity / 4 in stage units. Converting the scene's
distances to meters then multiplies candela/lumen by `metersPerUnit²` to preserve irradiance.
Blender's imported `energy = intensity * π`, its point-light rule `I = energy / 4π`, and the
exporter's `source_meters_per_unit` scale produce that result. The radius is not silently lost:
the exporter reports its value after `source_meters_per_unit` and states that Aether uses an ideal
point. `LEDmeetMat` therefore reports 3 source units = 0.03 m, while keeping the correct far-field
flux; no extra ×4 intensity factor is applied.

### Scene-level output

**Settings.** The options `samples_per_pixel`, `max_depth`, `working_color_space`,
`environment_map` and `environment_unit_nits` are written as inline `[render]` keys,
`tonemapper` as `[tonemap] tonemapper`, `post_tonemap_renderer` / `post_tonemap_reference` into
`[post_tonemap]`, and `haze_density` / `haze_height` into `[haze]`. Inline keys override the presets.

**Haze.** The format takes both `[haze]` keys or neither. When one of `haze_density` and
`haze_height` is above 0 and the other is not, the exporter reports it in its warnings
(`[haze] needs both density and height; only one is set, so no haze is exported`) and writes no
`[haze]` section, because a scene with one key is rejected. The two values are written with the
shortest decimal that parses back to the single-precision number Blender holds, so a scene reads
exactly what was set.

**Mesh bounds.** Every OBJ mesh block gets `bounds = { min = [...], max = [...] }`, the
object-space bounding box read back from the exported OBJ file after the axis conversion and the
modifiers. The renderers use it for culling instead of scanning the vertices.

**Node context.** Two custom properties on an object are written to its node: `description`
(string) becomes `description`, and `tags` (a comma-separated string or a list) becomes `tags`.
They never affect rendering.

**Metadata and link tables.** A scene with content gets a `[meta]` table with `generator`
(`blender_to_aether/<version>`), `title` and, when set, `description`. Each exported OBJ gets a
`[meta.link."<path>"]` table: `kind = "mesh"`, the triangle count, the group count (the number of
`usemtl` lines, at least 1), the object-space `bounds` with `frame = "object"`, and the object's
`description` when set. An explicitly given `environment_map` gets a `kind = "env"` link and every
`material_libraries` entry a `kind = "material-library"` link. An environment map that comes from a
preset is not linked, so the tables do not depend on the directory the scene is exported into.

**Units.** Geometry is exported unscaled and Aether scenes are in meters. The exporter inspects
the scene's unit system and scale length, but its warning is added after the warnings have been
reported, so the warning is not shown: a scene in imperial units or with a scale length other than
1 exports silently at the wrong scale.

### What the exporter does not write

| Format feature | Why |
|----------------|-----|
| `type = "box"`, `type = "sphere"` | Analytic shapes are authored by hand; Blender geometry always exports as a real OBJ |
| `opacity_micromaps` | Written by the exporter when `bake_opacity_micromaps` is on, otherwise assembled by hand from `tools/omm_bake.py` output (`--write` injects into `[[mesh]]`) |
| Flat `[[instance]]` blocks | Every object becomes a `[[node]]`; the parser resolves the same flat list |
| `[meta]` `schema`, `version`, `model`, `units`, `assembly` | The parser's defaults hold for an export (`aether-scene`, `1`, `openpbr`, `m`, empty); `title` and `description` are the two keys the export writes |

## Direct USD scene converter: `usd_to_aether`

`usd_to_aether` reads the composed stage through OpenUSD `pxr`, without Blender. The pipeline is
**source importer → shared Aether IR → shared scene/OBJ writer**; the IR and writer also serve the
glTF frontend. The IR uses meters, Y-up, −Z forward, xyzw quaternions and Aether's UV orientation.

```bash
python -m usd_to_aether input.usda out/scene.scene.toml --camera renderCam_mainCU --force
```

- Reads nodes/transforms, visibility, mesh topology, indexed and constant/uniform/vertex/
  face-varying UVs and normals, material bindings and `materialBind` GeomSubsets, perspective
  cameras, punctual/rect lights and dome environments. Subset assignments precede fan triangulation.
- Authored shading normals come from the mesh's builtin `normals` attribute. A degenerate
  (zero-length) authored normal is treated like a missing one: that corner takes the area-weighted
  geometric normal of its position and every other authored normal is kept - the rule `ObjImporter`
  applies to a corner without a usable `vn`.
- Converts composed OpenPBR/MaterialX networks to in-memory MaterialX documents and reuses
  `mtlx_to_aether` for graph evaluation, texture baking, UDIM variants and material TOML. USD's
  value-producing attributes resolve direct values, Material interface inputs and broken/valid
  connections; a stale value beside a winning interface connection is not mistakenly preferred.
  Image assets resolve against their authoring layer, and per-face UDIM variants are bound in the IR.
  Raw duplicate MaterialX inputs are reported in the conversion JSON. The default `first` policy
  matches MaterialX/OpenUSD's XML reader; `--duplicate-inputs last` is an explicit source-renderer
  compatibility reading, not ordinary USD composition, and `error` rejects duplicate declarations.
- `--camera` accepts a prim name/path. `--gate-width-mm` applies one explicit global camera gate
  with `--width`/`--height`; omitting it preserves the authored vertical aperture. `--ev100` and
  `--exposure-compensation-ev` control the imaging pipeline separately from scene content.
- Otherwise-unbound faces receive the explicit `openpbr_default` library. `--no-materials` skips
  composed-material conversion; `--material-library` references external OpenPBR libraries.
  `--max-resolution` applies one uniform texture resource limit.
- Preset references are omitted by default for arbitrary output directories. Inline render/camera/
  tonemap settings are available through the CLI; no malformed asset-tree-relative preset is written.

Source limitations are explicit. Editable nodes require representable TRS; `--flatten-world` instead
bakes exact static world matrices into positions/normals, including shear and mirrored winding.
`--refine` evaluates the restricted Catmull–Clark path (no crease/hole attributes, `edgeAndCorner`
boundaries and Catmull–Clark triangle rules), including independent UV/normal seam topology; other
subdivision fails explicitly. `--allow-unrefined` is a diagnostic cage export. Opaque matte objects
are preserved as primary-ray holdouts (`--matte-policy preserve`, the default); `omit` is diagnostic
only. Dome world rotation is preserved as `[render] environment_rotation`; the explicit
`--dome-policy unoriented` switch exists only for controlled diagnostics. Only lat-long maps and the
Y/scene pole convention on a Y-up stage are accepted; other mappings fail explicitly.
Color-temperature lights,
non-normalized sphere lights, animation, skins and morph targets are not
converted. The current importer supports Y-up stages and ordinary composed prims, not USD instance
proxies. Use the source renderer/Storm for visual inspection, but never as the volumetric oracle.

The `pxr` test suite covers composed values/interface precedence, direct geometry/UVs, subsets,
camera/light units, subdivision rejection and corrupt-input controls:

```bash
python tools/usd_to_aether/tests/run_tests.py  # Python with pxr, NumPy and Pillow
```

## Scene-only glTF converter: `gltf_to_aether`

`gltf_to_aether` imports `.gltf`/`.glb` scenes into the same IR and writer. It supports triangle
accessors (including interleaved and normalized buffers), nodes/TRS/matrices, perspective cameras
and `KHR_lights_punctual` with the specification's candela/lux units. It is a package under `tools/`
next to `scene_to_aether`; run `python -m` from that directory:

```bash
python -m gltf_to_aether input.glb out/scene.scene.toml --camera Camera --force
python -m gltf_to_aether input.gltf out/scene.scene.toml --material-map Slot=MyOpenPBRMaterial \
  --material-library materials/my_openpbr.materials.toml
python -m gltf_to_aether input.glb out/scene.scene.toml --force --convert-materials --prefer-dds
```

**Materials.** Faces carry their material by name. Without `--convert-materials` only the slot
names are retained: `--material-map` renames a slot to an externally authored OpenPBR material,
`--material-library` references external libraries, and a face without a material receives
`openpbr_default`, whose library is written next to the scene. With `--convert-materials` every glTF
material becomes a best-approximation OpenPBR Surface 1.1.2 material of the same name
(`tools/gltf_to_aether/materials.py`): `baseColorFactor`, `metallicFactor` and `roughnessFactor`
become `base_color`, `base_metalness` and `specular_roughness`; `KHR_materials_ior`,
`KHR_materials_transmission`, `KHR_materials_volume` and `KHR_materials_emissive_strength` become
`specular_ior`, `transmission_weight`, `transmission_color` with `transmission_depth` (meters to
centimeters) and `geometry_thin_walled`, and `emission_color` with `emission_luminance`;
`KHR_materials_pbrSpecularGlossiness` is reconstructed as metal-rough (adapted from Donut,
`tools/gltf_to_aether/DONUT-MIT-NOTICE.txt`). Textures are referenced in place, by a path relative
to the scene and with their color space (`map_base_color`, `map_orm`, `map_geometry_normal`,
`map_transmission_weight`, `map_emission_color`). The library is written as `<name>.materials.toml`
next to the scene and loaded from it; `<name>.materials.report.json` lists every material with its
`approximations` (`feature` and `choice`; an `occlusionTexture` is reported, not applied) and its
`bake_operations`; `<name>.scene.conversion.json`, written by every run, counts
`materials_converted`. `<name>` is the stem of the scene file. The output directory is created
when it does not exist yet, with and without `--convert-materials`; an existing
`<name>.materials.toml` is refused.

| Flag | Effect |
|------|--------|
| `--convert-materials` | Write `<name>.materials.toml` and `<name>.materials.report.json` from the glTF materials and load the library from the scene |
| `--prefer-dds` | Reference the same-stem `.dds` next to a referenced image when that file exists. A texture with `MSFT_texture_dds` takes the `source` image the extension names and follows the same rule without the flag |

A texture operation the format cannot express is refused rather than baked, because the command
supplies no baker: a factor other than 1 multiplied into a base-color, metallic-roughness or
transmission texture, a normal-map `scale` other than 1, `MASK` or `BLEND` alpha taken from the
base-color texture, and the specular-glossiness texture pair. An inline image, a missing texture
file and any other material extension are refused too. The run then prints `ERROR: <reason>` and
exits 1 with nothing written. The converter currently rejects non-triangle modes, sparse accessors,
non-perspective cameras, negative scale and non-TRS matrices rather than changing their meaning.
Animation, skins and morphs are not converted, and no texture is copied or converted.

### Tests

```bash
python tools/gltf_to_aether/tests/run_tests.py
python tools/gltf_to_aether/tests/test_materials.py
```

What the two scripts check is listed under [Python tests](#python-tests).

## USD metadata audit

Reads a USD stage through Blender's bundled OpenUSD and writes JSON; it does not import, modify or
render the scene. Composed material bindings, `st` count/interpolation, Arnold visibility chains,
matte flags, light input values and camera projection parameters remain available even when a DCC
importer discards them.

```bash
blender -b --python tools/blender_usd_audit.py -- input.usda output.json
blender -b --python-exit-code 1 --python tools/test_blender_usd_audit.py
```

The test constructs an in-memory USD stage and checks six metadata contracts without external assets.

## Lat-long environment rotation

Rotates an equirectangular EXR into a new file while preserving scene-referred values and dimensions.
Angles are XYZ Euler degrees, local-to-world (`Rz @ Ry @ Rx`). Its direction convention is the renderers':
`u = atan2(z,x)/(2π)+0.5`, `v = acos(y)/π`, with `v=0` at +Y. World output rays sample the source through
the inverse rotation. Filtering is bilinear with horizontal wrap and vertical clamp.

```bash
python tools/rotate_latlong.py input.exr output.exr --rotation -21.9 -846.5 5.3
python tools/test_rotate_latlong.py
```

The CPU test covers direction round trips, a known 90-degree turn and identity resampling. OpenEXR is
needed only for file I/O; the array functions use NumPy.

## MaterialX to TOML converter: `mtlx_to_aether`

Converts an OpenPBR MaterialX library (`.mtlx`) into an Aether material library
(`<name>.materials.toml`). MaterialX documents are XML; the converter parses the XML directly with
`xml.etree.ElementTree` and needs neither the MaterialX Python bindings nor a native library.

```bash
python tools/mtlx_to_aether/mtlx_to_toml.py input.mtlx [output] [--colorspace lin_rec709_scene|lin_rec2020_scene] [--force]
python tools/mtlx_to_aether/mtlx_to_toml.py input_dir output_dir --normalize-udim --texture-dir output_dir/textures --manifest output_dir/manifest.json
```

| Argument | Meaning |
|----------|---------|
| `input` | The `.mtlx` file or a directory of them |
| `output` | Output file, or a directory (a path that exists as a directory or ends with a slash); the file is then named after the input. Omitted: `<input name>.materials.toml` next to the input |
| `--colorspace` | Overrides the library's `colorspace` |
| `--force` | Overwrite an existing output file; without it an existing file is an error |
| `--texture-dir` | Where derived textures are baked and deduplicated; default `<output>/textures` |
| `--no-bake` | Keep only direct source-image references; graphs needing baking are errors |
| `--normalize-udim` | Escape raw `<UDIM>` tokens in copies of malformed source documents and report each copy; originals are untouched |
| `--normalized-dir` | Where normalized copies go, outside the source tree |
| `--allow-unsupported` | Keep the default of an input that cannot be realized and report it instead of failing |
| `--duplicate-inputs` | `first` (MaterialX `getInput` behavior), `last`, or `error` |
| `--max-resolution` | Optional box-filter limit on the longest texture axis |
| `--manifest` | JSON manifest of materials, UDIM variants, texture paths/color spaces and unresolved inputs |

Exit code 0 on success, 1 when the input is missing, is not OpenPBR, cannot be parsed, needs a
required bake, or the output exists. Every converted document is reported; a directory conversion
also reports variants, source/derived textures, unsupported inputs and normalized documents.

What it converts:

- Every `open_pbr_surface` node and its connected graph, not only direct root children. Materials are
  named after their `surfacematerial`, else after the surface node.
- Literal inputs use their OpenPBR names. The graph resolver follows image nodes and supports
  `geompropvalue`, `colorcorrect`, `extract`, `invert`, `combine3`, `remap`, `ramp4`,
  `heighttonormal` and `normalmap`. Unsupported nodes are named and fail unless
  `--allow-unsupported` is set.
- Color maps are decoded from their declared source space before mathematical operations and
  baked back with the matching color space. Raw data, including transmission scatter, is never
  sRGB-encoded. Normals retain MaterialX channel operations and remap exactly once.
- `specular_roughness` and `base_metalness` become one packed ORM map (R=1, G=roughness,
  B=metalness), avoiding the separate `map_specular_roughness`/`map_base_metalness` slots that are recorded but
  not uploaded by Harmonia. Direct references remain available in `--no-bake` symbolic mode.
  Scalar/ORM outputs whose values already lie exactly on the 8-bit grid stay uint8; non-grid values
  are written as uint16 PNG with an explicit big-endian RGB/RGBA16 writer, so Pillow cannot silently
  reduce RGB16 to RGB8. The graph suite independently decodes the PNG bytes and checks every source
  code value.
- `transmission_depth` and `subsurface_radius` are OpenPBR lengths in centimeters and
  `thin_film_thickness` is in micrometers, exactly as the specification's Parameter reference defines
  them, and the converter writes them unchanged: Aether stores every OpenPBR parameter with its
  OpenPBR name, type, default and unit, and a renderer that works in another unit converts when it
  loads the material. Active subsurface/thin-film materials materialize omitted defaults (1 cm and
  0.5 µm). An explicit `unit` other than OpenPBR's own length units is rejected rather than guessed.
- Derived `emission_luminance` textures preserve OpenPBR's [0,∞) HDR range: the converter normalizes
  the texture by its authored maximum and writes that maximum as the material scalar. The renderers
  multiply the two, so no highlight energy is clipped. Ordinary [0,1] weight masks are not scaled.
- All Aether map slots are emitted: base color, normal, ORM, emission color/luminance, coat
  normal/tangent/weight, tangent, opacity, transmission weight/color/scatter, subsurface color/weight
  and fuzz weight.
- UDIM materials produce `<material>_<tile>` variants and a manifest entry for each tile. The
  manifest also records duplicate inputs, dropped tiles and unsupported inputs. The scene
  assembler uses it to split and bind geometry by tile.

### Converted-package texture resizing

`tools/mtlx_to_aether/package_textures.py` post-processes one converter output directory (`materials/` plus `manifest.json`).
It converts every referenced source/derived image to PNG, deduplicates resolved paths, rewrites all
material references and applies a longest-axis cap with Lanczos filtering. RGB/RGBA PNG16 and 16-bit
TIFF inputs stay uint16 through decode, resize and write; there is no Pillow RGB8 round trip. The
output manifest records dimensions, precision, hashes, byte counts and any oversize problem.

```bash
python tools/mtlx_to_aether/package_textures.py converted_dir small_dir --max-dimension 1024
```

Source and output directories must differ. Resizing occurs in each image's encoded/sampled space; no
color-space conversion or material parameter change is performed. The graph suite includes a synthetic
RGBA16 + RGB package and checks deduplication, path rewrites, dimensions and preserved values above 255.

**OpenPBR only.** A document without an `open_pbr_surface` node is rejected. When it uses another
surface model (`standard_surface`, `gltf_pbr`, `disney_principled`, `usd_preview_surface`) the
error names it. Standard Surface, OpenPBR's predecessor, is what most third-party libraries still
ship; reliable OpenPBR sources are the MaterialX example library and the OpenPBR reference
repository.

### Tests

```bash
python tools/mtlx_to_aether/tests/run_tests.py
```

For each OpenPBR fixture in `tools/mtlx_to_aether/tests/fixtures/` the converter regenerates the
library and compares it byte for byte with the golden file of the same name in
`tools/mtlx_to_aether/tests/expected/`. The fixture whose name starts with `not_openpbr` must be
rejected. 17 fixtures: 16 golden conversions and one rejection; exit code 0 when all pass.

Graph conversion has a separate suite:

```bash
python tools/mtlx_to_aether/tests/run_graph_tests.py
```

It checks pixel-level channel operations, color spaces, ORM composition, UDIM variants and manifests,
duplicate policies, normalization, content-hash deduplication, command-line behavior and bounded
8/16-bit texture packaging. Negative controls cover malformed UDIM, an unsupported node and deliberately
broken channel operations.
`tests/validate_libraries.py` validates converted TOML against Aether's keyword tables; the local
`aether-validate` build then checks that all material references assemble into a scene.

### Examples

`tools/mtlx_to_aether/examples/shader_ball.mtlx` and `tools/mtlx_to_aether/examples/bunny.mtlx`
are OpenPBR libraries whose material names match the five zones of `assets/shader_ball.obj` and the
`assets/bunny.obj` scene. Converting them gives drop-in replacements for
`assets/shader_ball.materials.toml` and `assets/bunny_shaderball.materials.toml`:

```bash
cd tools/mtlx_to_aether
python mtlx_to_toml.py examples/shader_ball.mtlx examples/shader_ball_openpbr.materials.toml --force
python mtlx_to_toml.py tests/fixtures/open_pbr_carpaint.mtlx out.materials.toml
```

(`--force` is needed in the first command because the committed example output already exists.)

### MaterialX's official OpenPBR examples

The ten official MaterialX OpenPBR examples (the OpenPbr folder under
resources/Materials/Examples of the MaterialX repository) are gathered in this repository:
default, aluminum_brushed (anisotropy), carpaint (coat), glass (dispersion), honey (transmission
scatter), ketchup (subsurface), lightbulb (emission), pearl (thin film, subsurface, coat),
soapbubble (thin film, thin-walled) and velvet (fuzz). Each is a flat document: an
`open_pbr_surface` root, literal inputs and no node graphs. All ten convert without a dropped
parameter.

| In the repository | Content |
|-------------------|---------|
| `tools/mtlx_to_aether/tests/fixtures/open_pbr_*.mtlx` and their goldens | The ten sources, as conversion tests |
| `assets/openpbr_mtlx.materials.toml` | The ten materials merged into one library, under their upstream names |
| `assets/openpbr_mtlx.scene.toml` | A showcase with the ten materials on spheres |

`Glass`, `Pearl` and `Velvet` also exist in other asset libraries. A material of the same name in a
later-loaded library replaces the earlier one, so a scene must not load both libraries.

## OBJ transform: `obj_transform.py`

Rotates, translates or scales a Wavefront OBJ file and writes a transformed copy. It rewrites the
`v` lines (and, for rotations, the `vn` lines) and copies every other line unchanged. It preserves
the file's encoding, line endings and numeric precision. When input and output are the same file,
the result is written to a temporary file in the same directory and moved over the input, so an
in-place edit never truncates the source.

```text
python tools/obj_transform.py rotate    <x|y|z> <90|180|270> <input.obj> <output.obj>
python tools/obj_transform.py translate <x|y|z> <offset>          <input.obj> <output.obj>
python tools/obj_transform.py scale     <factor>                    <input.obj> <output.obj>
```

| Command | Effect |
|---------|--------|
| `rotate <axis> <angle>` | Rotates positions and normals by 90, 180 or 270 degrees about the axis. Only axes are swapped and signs flipped, on the original number tokens, so every value survives byte for byte and four 90° steps are an exact identity |
| `translate <axis> <offset>` | Adds an offset to one axis of every position; normals, texture coordinates and faces are untouched |
| `scale <factor>` | Multiplies every position by one factor; normals, texture coordinates and faces are untouched |

```bash
python tools/obj_transform.py translate y -0.21 input.obj output.obj   # offset Y by -0.21
python tools/obj_transform.py scale    0.1    input.obj output.obj    # uniform scale by 0.1
python tools/obj_transform.py rotate   y 90    input.obj output.obj    # +90 degrees about Y
python tools/obj_transform.py rotate   y 90    input.obj input.obj     # in place
```

Exit code 0 on success, 2 when the angle is not 90, 180 or 270, the offset or factor is not a
number, or a line to transform holds a token that is not a number. Lines with fewer than three
coordinates are copied unchanged. The streaming engine lives in the shared module
`tools/_obj_transform.py`.

### Tests

```bash
python tools/test_obj_transform.py
```

Covers the nine rotations on `v` and `vn` lines, translate and scale goldens, the byte-exact
4 × 90° and 2 × 180° identities, CRLF preservation, extra vertex-color columns, short `v` lines,
safe in-place edits and the exact validation messages and exit codes.

## OBJ bounds: `obj_bounds.py`

Computes the object-space axis-aligned bounding box of an OBJ file's vertices and prints it as an
Aether `bounds` block. The box can be written into the `[[mesh]]` entry of a scene so that the
renderers can cull against it without scanning the vertices.

```bash
python tools/obj_bounds.py assets/shader_ball.obj                                   # block on stdout
python tools/obj_bounds.py assets/shader_ball.obj --write assets/shader_ball.scene.toml  # inject into the scene
python tools/obj_bounds.py assets/shader_ball.obj --sphere                           # plus a bounding sphere
```

| Argument | Effect |
|----------|--------|
| `input` | The OBJ file |
| `--write PATH` | Replace or add `[mesh.bounds]` under the `[[mesh]]` entry whose `path` names the OBJ file, and rewrite the scene atomically |
| `--sphere` | Also compute a Ritter bounding sphere (`center`, `radius`) and print or write it as `[sphere]` / `[mesh.sphere]`; the scene parser ignores the sphere table |
| `--pretty` | Align the `=` signs in the emitted TOML |
| `--quiet` | Suppress the summary lines |

Output: a summary on stderr (`<file>: <n> vertices, AABB min=(...) max=(...)`), the TOML block on
stdout (or `wrote [mesh.bounds] into <scene>` with `--write`). The block looks like this:

```toml
# object-space bounds for shader_ball.obj (12345 vertices)
[bounds]
min = [-13.46, 0.21, -13.46]
max = [13.46, 26.78, 11.55]
```

Only `v` lines are read; `vn`, `vt` and `f` lines are ignored, because the bounding volume of the
vertex set is the bounding volume of the mesh. Numbers are printed with ten significant digits.
Exit code 0 on success, 1 when the input or the scene file does not exist, the OBJ has no vertex,
or no `[[mesh]]` entry matches.

### Tests

```bash
python tools/test_obj_bounds.py
```

Covers the AABB computation, the TOML block round trip, the exclusion of `vn`, `vt` and `f` lines,
the empty-OBJ rejection, the Ritter sphere enclosure and the `--write` injection.

## Opacity micromap baker: `omm_bake.py`

Bakes an opacity micromap (`VK_KHR_opacity_micromap`) from an OBJ file and the opacity texture of
a material, producing the Aether asset pair that `aether::OmmImporter` reads: a `.omm` text sidecar
and a `.micromap.toml` descriptor. The micromap is the bake product of the mesh's UVs and the
material's `map_geometry_opacity`; the scene references it per OBJ group on the mesh. There is no alpha-test
threshold anywhere in the chain: the opacity is a presence weight, and the bake records a definite
state only where the opacity is provably 0 or 1.

The format of the two files is described in the
[README](../README.md#opacity-micromaps).

```bash
# scene-driven: bake the groups whose material declares map_geometry_opacity and inject the references
python tools/omm_bake.py --scene assets/shaderball_checker.scene.toml --mesh shader_ball_omm --write

# explicit: bake given groups from one material's map_geometry_opacity
python tools/omm_bake.py assets/shader_ball.obj \
    --material-lib assets/shaderball_checker.materials.toml \
    --material CheckerBall --groups BallSurface,BaseFoot

# write an NxM-cell checkerboard opacity PNG
python tools/omm_bake.py --emit-checker 256 256 8 8 assets/checker_opacity.png

# re-bake from the recorded sources and compare
python tools/omm_bake.py --check assets/shaderball_checker_omm.micromap.toml

# print one triangle's sub-triangle states
python tools/omm_bake.py --inspect assets/shaderball_checker_omm.micromap.toml --group BallSurface --triangle 0
```

| Argument | Effect |
|----------|--------|
| `<obj>` | Input OBJ (explicit mode) |
| `--scene TOML`, `--mesh NAME` | Scene-driven mode |
| `--material-lib TOML`, `--material NAME` | Explicit mode |
| `--groups G1,G2` | Groups to bake (required in explicit mode; a filter in scene mode) |
| `--level N` | Subdivision level, default 2: `4^N` sub-triangles per triangle |
| `--format 1` or `--format 2` | State format, default 2 (four states). 1 is two states |
| `--out-omm PATH`, `--out-toml PATH` | Output paths. Default: `<stem>_omm.omm` and `<stem>_omm.micromap.toml` in the scene's directory (scene mode) or the OBJ's directory; the stem is the scene name without `.scene.toml`, or the OBJ name |
| `--write` | Inject `opacity_micromaps` into the scene's `[[mesh]]` entry (scene mode only) |
| `--emit-checker W H CELLSU CELLSV OUT` | Write a checkerboard opacity PNG and exit |
| `--check TOML` | Re-bake from a descriptor's recorded sources and compare with the stored sidecar |
| `--inspect TOML --group NAME --triangle N` | Print the sub-triangle states of one base triangle with their space-filling-curve indices |
| `--quiet` | Suppress progress and summary lines |

**Scene-driven mode** reads the scene's first material library and the first `[[instance]]` block
of the named mesh. The keys of that instance's `materials` map are the group names; a group is
baked when its material declares `map_geometry_opacity`. `[[node]]` blocks are not read, so a scene that
places its mesh through a node (every Blender export) needs a hand-written `[[instance]]` or the
explicit mode. Group names are the OBJ's `o`/`g` names.

**How a triangle is classified.** For each sub-triangle the baker takes the range of the opacity
texture over the sub-triangle's whole UV footprint (its texel-space bounding box grown by one
bilinear tap), multiplied by the material's `geometry_opacity`, and samples with the renderer's
convention (wrap-repeat, no V flip):

| Opacity range | Four states | Two states |
|---------------|-------------|-------------|
| everywhere 0 | transparent | transparent |
| everywhere 1 | opaque | opaque |
| mixed | unknown-opaque (traversal asks the shader) | transparent |

Four states is the default because the two unknown states make the micromap an accelerator rather
than a second, coarser definition of the cut-out: a sub-triangle that straddles a cut-out edge is
handed back to the renderer's exact per-hit test, so a micromapped mesh renders identically to the
same mesh without one. A triangle whose sub-triangles all share a state collapses to a `S` line. A
triangle without texture coordinates becomes `S -4` (unknown-opaque). The opacity of a texel is its
alpha channel when the image has one, else its Rec.601 luminance.

The baker's OBJ reader triangulates polygons by fan; the importer skips non-triangles.

**Outputs.** `<name>.omm` holds one `G <group>` section per baked group and, per base triangle in
OBJ face order, one `T <level> <format> <hex>` or `S <special>` line. `<name>.micromap.toml` holds
`format = "omm-text/v1"`, the recorded sources (`source_obj`, `source_scene`, `source_material_library`,
`source_texture`) for `--check`, the defaults, the `[data]` sidecar reference and one `[[group]]`
table with `name`, `source_material`, `triangle_count`, `record_count` and the `usage` histogram.
Progress and the per-group summary go to stderr:

```text
  BaseFoot: 10024 tris -> 3505 records + 6519 special [L2F2x3505]
```

**`--check`** re-bakes every recorded group from the recorded OBJ, texture and material library and
compares each triangle with the stored sidecar. It reports the first 20 differences and exits with
1 on any difference, 0 with `in sync with sources`. **`--inspect`** prints the level, format and
one `index : state` line per sub-triangle.

Exit codes: 0 success, 1 error (an argument problem, a missing file or group, a material without
`map_geometry_opacity`, a malformed sidecar) or drift, 2 when Python is older than 3.11.

### Tests

```bash
python tools/test_omm_bake.py
```

Covers PNG encode and decode, the checkerboard, the space-filling-curve index (every sub-triangle
index is hit exactly once per level), the least-significant-bit-first packing against hand-computed
bytes, the collapse to special states, a full synthetic bake, the `.omm` round trip, the OBJ group
attribution and fan triangulation, the scene `--write` injection and the failure modes.

## Test scenes: `test_scenes.py`

Builds a deterministic test scene in headless Blender, exports it through the add-on and writes an
expectations file next to it. The committed fixtures in `assets/` are produced this way and read by
`tests/test_blender_roundtrip.cpp`.

```text
blender --background --python tools/test_scenes.py -- --scene <name> --out <dir>
```

Each run writes `<scene>.scene.toml`, the OBJ files, the camera preset and `<scene>.expected.json`
(the Blender world matrices of the meshed nodes; for the pose scene, Blender's evaluated vertex
positions at the listed frames). Repeated runs of the same scene give the same bytes.

| Scene | Covers |
|-------|---------|
| `hierarchy` | A three-level parent chain of empties, a shared mesh under different parents, a negative-scale grouping node, a parentless mesh |
| `animated` | Constant and Bézier keys, a rotation, a scale ramp, a mixed-mode location curve (split into same-mode tracks) |
| `simple`, `instancing` | A single cube; one mesh datablock referenced by two objects |
| `skinned`, `skinned_dqs` | A two-bone armature over a quad with blocky vertex-group weights and a `Smile` shape key keyed over frames 1 to 30; the two differ in `skin_blend` (`lbs` and `dqs`) |
| `skinned_pose` | Pose-bone animation: the root bone's location and the child bone's rotation keyed |
| `camera_orbit`, `skinned_orbit`, `camera_static` | A camera bound to a node: on an orbiting pivot, together with the skinned fixture, and without any animation |
| `feature_matrix` | Every scene-level export option, a two-slot object with `usemtl` groups, node `description` and `tags`, computed bounds and link tables |

The three camera scenes take the `meadow_64spp_8bounce` render preset and switch the camera export
on, because a factory-empty scene has no lights and the direct-light preset would render black.

## OpenPBR parity probe suite: `gen_openpbr_probe.py`

Generates the OpenPBR 1.1.2 parity-probe suite: a checkered studio sweep and, per scene, one shader
ball that carries a single material under test, each under four lighting configurations (IBL on or
off × analytic light on or off). The script reads no input; repeated runs give the same files. The
committed suite in `assets/` is produced this way.

```text
python tools/gen_openpbr_probe.py [--out <dir>] [--dry-run]
```

| Argument | Effect |
|----------|--------|
| `--out <dir>` | Output directory; created when it does not exist and its files are overwritten. Default: `assets/` of the repository the script belongs to, derived from the script's own location and independent of the current directory |
| `--dry-run` | Write nothing: print the output directory and the number of files a run would write, then the same summary lines as a run |
| `-h`, `--help` | Print the usage; nothing is generated, whatever else the command line holds |

Importing the module writes nothing. `--help` and `--dry-run` need no Pillow; a run does.

| Output | Content |
|--------|---------|
| `checker.png` | A sharp 2 × 2 checker (256 px, 128 px tiles): the base-color map of the sweep |
| `probe_sweep.obj` | The studio sweep, one bent plane (flat floor, circular bend, vertical backdrop) with arc-length UVs, so the checker squares are square in world space |
| `probe.materials.toml` | `CheckerRig`, `NeutralPlastic` and the 26 probe materials: 18 single-parameter materials (`s_*`) and 8 combinations (`c_*`) |
| `probe_calibration__<config>.scene.toml` | The sweep alone, once per lighting configuration: the baseline |
| `probe_<material>__<config>.scene.toml` | 26 materials × 4 configurations = 104 scenes: the sweep plus the shader ball, scaled 2×, with the material under test on its `BallSurface` group and `NeutralPlastic` on the other groups |
| `probe_env_only.scene.toml` | The environment map without geometry (4 samples per pixel, depth 1): the alignment baseline |

`<config>` is `ibl_only`, `analytic_only`, `both` or `neither`: 109 scenes in total. Every scene
selects the ACES tone mapper with an inline `[tonemap] tonemapper = "aces"`, the one key that
`[tonemap]` has ([Settings sections](../README.md#settings-sections)). All scenes but the last
render at 256 samples per pixel with `max_depth = 12`; the IBL configurations reference
`bonifacio_aragon_stairs.exr` and the analytic configurations add one rectangular 60-nit key light.
The hero scenes link `assets/shader_ball.obj` by name instead of copying it, so the suite belongs
next to that file and the environment map.

Exit codes: 0 after the suite is written and the summary (`wrote probe suite into <dir>` and the
counts) is printed, or after a dry run prints `dry run: would write <n> files into <dir>; nothing is
written` with the same counts; 1 with a traceback when Pillow is missing (nothing is created, not
even the directory) or an output file cannot be written; 2 for a usage error, which is what a bare
directory argument is now - before `--out` existed, the script took any first argument as the
output directory. The script has no test of its own.

## Python tests

Each Python tool has a self-contained test script (standard library only, temporary directory,
exit code 0 on success):

```bash
python tools/mtlx_to_aether/tests/run_tests.py
python tools/scene_to_aether/tests/run_tests.py
python tools/scene_to_aether/tests/test_openpbr_table.py
python tools/gltf_to_aether/tests/run_tests.py
python tools/gltf_to_aether/tests/test_materials.py
python tools/test_obj_transform.py
python tools/test_obj_bounds.py
python tools/test_omm_bake.py
```

They are not registered with CTest. `test_openpbr_table.py` pins the shared OpenPBR table to the
converters' defaults and to the keyword tables of the C++ loader, the two length conversions, the
validation with its negative controls (a renderer key, a misspelled input, an old key name, a value
out of range) and a written library read back.

The two glTF scripts test the [glTF converter](#scene-only-gltf-converter-gltf_to_aether).
`tools/gltf_to_aether/tests/run_tests.py` imports a GLB with geometry, UVs, cameras, lights, an
explicit OpenPBR mapping and an unbound mesh through the library and through the command line:
accessors, the UV orientation, slot renaming with `--material-map`, the camera, the
`KHR_lights_punctual` units and range, the default material for unbound faces, that no glTF PBR
factor leaks into the scene, `--convert-materials` (the library written, `baseColorFactor` and
`metallicFactor` mapped, the two reports written, the scene and the library written into a
directory that did not exist yet) and the rejection of a hierarchy-induced shear. `tools/gltf_to_aether/tests/test_materials.py` converts
synthetic materials over placeholder texture files, without a scene: the direct maps of a textured
metal with their color spaces and a written library read back; an `MSFT_texture_dds` source and the
same-stem DDS fallback of `--prefer-dds`; transmission with a volume (the attenuation color,
`attenuationDistance` in meters becoming `transmission_depth` in centimeters, the thickness texture
reported); a specular-glossiness material whose texture pair becomes a bake request, refused without
a baker and reported with one; the base-color, metallic-roughness and normal-scale requests of a
factored metal and the alpha-mask request of a masked material; an HDR `emissiveFactor` as normalized
color and luminance; the dielectric and the metal known answers of the specular-glossiness
reconstruction; and a missing texture and an unknown extension rejected.

The exporter's light conversion needs `bpy` and runs inside headless Blender. Its oracles are what
Blender defines, none of them the exporter's own code: the conversion functions and the unit-scale
law with its negative control, object scale folded into area lights with Normalize on and off, the
spot cone edges, the rejection of zero, negative and non-finite power and of unsupported lights, a
scene with known world transforms and powers exported through the real operator and parsed back,
the export options through the real operator, and the identical files of a light-free scene exported
with `include_lights` on and off. It exits 1 on any failure:

```text
blender --background --factory-startup --python-exit-code 1 --python tools/test_blender_lights.py
blender --background --factory-startup --python-exit-code 1 --python tools/test_blender_camera.py
blender --background --factory-startup --python-exit-code 1 --python tools/test_blender_meshes.py
blender --background --factory-startup --python-exit-code 1 --python tools/test_blender_default.py
blender --background --factory-startup --python-exit-code 1 --python tools/test_blender_openpbr_materials.py
blender --background --factory-startup --python-exit-code 1 --python tools/test_blender_omm.py
```

The opacity-micromap script (`test_blender_omm.py`) exports single-material, two-material and non-PNG
cut-out fixtures with `bake_opacity_micromaps` on and off: it checks that the default export is
unchanged, that `opacity_micromaps` keys equal ObjImporter `g.name` sub-mesh labels and match
`[[group]]` / `.omm` groups, that `omm_bake.py --check` re-bakes without drift, that non-PNG opacity
textures are skipped with a warning without failing the export, that the materials report lists every
material the faces use as exported with its maps, and that `aether-validate` (when built under
`build/`) accepts both scenes.

The camera script checks horizontal, vertical and automatic sensor fit over landscape, square and
portrait aspects, the sourced OpenPBR title-camera numbers, and invalid-aspect rejection. The default
script exports an unbound mesh through the real operator and parses both the scene binding and the
explicit OpenPBR default library; it also checks that the materials report is written only when a
material was looked at and names a non-OpenPBR material as `skipped-non-openpbr`.

The OpenPBR material script needs Blender 5.4 Alpha or newer (never 5.3 or earlier) and runs no render. Its oracles are the
specification, the node itself and `mathutils`: every available socket of the node is an OpenPBR 1.1.2
input of the right kind and default; the capability probe finds no factor sub-socket in this build and
is checked against a socket that exposes one; a parameter table built with the node and exported again
is the same table, including a map's UV transform, wrap and filter; 2 cm and 0.35 um are the same
physical lengths in a meter scene and in a centimeter scene; the V-flip conversion of a texture
transform lands on the same texel as Blender's lookup for ten transforms on a grid of UV points, with
`mathutils` as the oracle and the unconverted rotation as the negative control, and the fold of a
Mapping node and the node's own texture mapping equals the two stages; 22 sampling settings of an
Image Texture node are exported with the keys the format defines (the node's own transform, a Mapping
node, both foldable, two Mapping nodes, a muted node, reroutes, the four wrap modes, the four filters,
the three projections - exported exactly, no approximation, and shown again by `build_node` as the
node's own projection of `Texture Coordinate.Object` and read back), 40 graphs are refused for what
they set on a texture, each refusal naming its
node and the setting (a rotation before a non-uniform scale, a Mapping node of another type or with a
linked or missing input, a rotation about X or Y, the parts of a texture mapping the format has no key
for, a transform together with a projection, a `projection_blend` other than 0 for each projection, a
vector from another coordinate system, a UV
Map node naming a layer the export does not carry), and 60 graphs in all are refused, each naming its
node; every one of the 22 exported and the 40 refused settings is then exported through the real
operator, where the library keys, the report's `metadata` and `approximations` per texture and the
console lines agree and the library is the shared writer's file byte for byte; a node at its defaults
writes no metadata key; the OBJ carries the active render UV layer and a UV Map node naming it exports;
a DirectX normal map referenced in place is refused because there is nowhere to write the flipped
file; Blender material settings and linked Volume/Displacement/Thickness outputs are warnings that
name the material; and through the real operator, the library is written with a material's
`description` and `tags`, its textures copied and referenced by the scene, the report lists every
material with its status and maps and is the same for the same scene, an OpenPBR node is found behind
reroutes, only the slots faces use are inspected, nothing is written when the option is off, an
inexact graph on a used slot cancels the export before the scene and the library are written, leaving
a report that holds the refusal. With `AETHER_FAIL_BEFORE=1` the script records a failed check and
goes on, and exits 1 listing them: against the exporter before the sampling metadata it lists 320
failed checks in 118 sections, every new item with that exporter's own refusal, and against this one
none. A Normal Map node in
the DirectX convention is judged without Blender: the script writes its own PNG (zlib) and EXR files,
exports, decodes the converted `textures/<stem>_opengl.<ext>` with its own readers and compares every
pixel - an 8-bit PNG (`G == 255 - G0`), a 32-bit float EXR and a half-float EXR (`G == 1 - G0` within
the precision of the file; red, blue and alpha the same) are converted, the library references the
converted file, the report carries the `conversion` and the console one line per converted map; the
same image in the OpenGL convention is copied byte-identical (SHA-256) with no conversion; a 16-bit
PNG is converted or refused naming the image and the format, as the build's writer measures (refused
on 5.4.0 Alpha).

## Repository checks

Six scripts support the C++ side of the repository. The commands in context are in the
[README](../README.md#testing).

| Script | Purpose | Exit codes |
|--------|---------|------------|
| `tools/check_arch.py` | Checks the include graph of `src/` against the contract in `ARCHITECTURE.md` | 0 clean, 1 violations, 2 configuration or usage error, 77 skipped |
| `tools/check_docs_refs.py` | Checks every tracked Markdown file: relative links and, with `--strict`, backticked repository paths must resolve in the clean checkout | 0 clean, 2 findings, 1 usage or I/O error, 77 selftest skipped |
| `tools/check_dead.py` | Finds orphan headers, sources that are never compiled and `FetchContent_Declare` names that are never consumed | 0 clean, 1 findings, 2 usage error, 77 nothing to scan |
| `tools/check_seams.py` | Checks the `#include` lines of the sources against the include rules of `tools/check_seams.toml` | 0 clean, 1 findings or a broken contract, 77 no contract or nothing scanned |
| `tools/check_tidy.py` | Runs clang-tidy over `build/compile_commands.json` in parallel | 0 clean, 1 error-category findings, 77 clang-tidy or database missing |
| `tools/coverage.py` | Builds the instrumented tree, runs the tests and prints the line coverage of `src/` | 0 report produced, 1 failure, 77 LLVM tools missing, 2 usage or configuration problem |

```text
python tools/check_arch.py [--repo DIR] [--doc FILE] [--report] [--json] [--diagram] [--derive [--scan DIRS] [--out FILE]] [--selftest] [--version]
python tools/check_docs_refs.py ROOT [--strict] [--local] [--config FILE]
python tools/check_dead.py [--repo DIR] [--family DIR] [--report] [--version]
python tools/check_seams.py [--repo DIR] [--contract FILE] [--version]
python tools/check_tidy.py [--db PATH] [--jobs N]
python tools/coverage.py [--build DIR] [--skip-build] [--show]
```

### check_arch.py

The document is the contract: the rules live in the `arch` block of `ARCHITECTURE.md`, and the
script extracts the include graph of the sources and compares the two (see
[ARCHITECTURE.md](../ARCHITECTURE.md)). A run prints `<n> architecture violation(s):` followed by
one line per violation; a clean run ends with `architecture clean (...)`, naming what was checked.

| Argument | Effect |
|----------|--------|
| `--repo DIR` | Repository to check (default: the directory above the script) |
| `--doc FILE` | Contract document; a relative path resolves against `--repo` (default: the first existing `ARCHITECTURE.md` in the repository's `docs` directory, in the repository root or next to this script) |
| `--report` | Also print the layer stack and the measured module graph, including the report-only smells |
| `--json` | Print the summary as JSON |
| `--diagram` | Regenerate the diagram section of `ARCHITECTURE.md` from the rules; a stale diagram section fails every check |
| `--derive [--scan DIRS] [--out FILE]` | Draft an `ARCHITECTURE.md` from the measured include graph, written to a file or to stdout |
| `--selftest` | Run the engine's own tests on synthetic fixtures in a temporary directory |

### check_docs_refs.py

The vendored engine of the documentation-reference check (every repository of the family carries
the same file). It reads every tracked Markdown file and reports two classes: a relative link
whose target resolves to nothing is always a finding; a backticked, path-like token that names no
tracked file is a warning, or a finding with `--strict`. The truth is the clean checkout
(`git ls-files`), so `--local` is needed to accept generated artifacts. The settings live in
`.check-docs-refs.toml` at the root: extensions and path prefixes that count as references,
skipped files and directories, generated prefixes, and the sibling repositories whose paths are
trusted. The check is registered as the CTest test `test_docs_refs` and runs in the CI lint job.

### check_dead.py

Its CPU receipts run as `tools/test_check_dead.py` (`test_check_dead`, label `analysis`,
always registered): synthetic trees including a case-sensitive filesystem simulation, since a
scanner that lowercases paths must still open files by their exact on-disk case.

Three checks, each printed as `PASS` or `FAIL` with a count: `orphan-headers` (headers that no
file includes), `never-compiled` (`.cpp` files that are in no compile database and that no CMake
file names) and `fetchcontent` (declared but never consumed dependencies). With `--family DIR`, a
header that has no consumer in this repository is looked up in the sibling repositories under the
directory; a header that a sibling includes is reported as information and is no finding.

A finding needs a look before anything is deleted. A justified finding is listed in
`tools/check_dead.exceptions`, one entry per line: `<check> <path-or-name> <reason>`. Real dead
code is deleted instead.

### check_seams.py

The seam gate (the same file in every repository of the family). A seam is an interface two
parts of the family agree on; the gate turns the major seams of the family (Harmonia's
architecture plan, "Architecture seams") into include rules, so a seam is checked on every
build instead of remembered. The rules live in the per-repository contract
`tools/check_seams.toml` as `[[seam]]` tables (`name`, `scope`, `forbidden`, `allowed`,
`permitted`); nothing is per-repository in the script. In this repository one rule holds: the
plain-data layer (`src/aether/types/`) includes nothing of the reader layer (`aether/format/`)
- it is what every reader and every consumer agree on. A run prints one `info` line per rule
(the files in scope), then one `seam  <name>: <file>:<line>: #include "<path>"` line per
finding; a clean run ends with `check_seams: clean (<n> files, <n> rule(s))`. A finding is
fixed in the includer or by moving the code behind the seam; the allow-list names the module
that owns a seam, never a convenience. `tools/test_check_seams.py` runs the gate's receipts on
synthetic trees in a temporary directory (CPU only, no build).

Exit codes: 0 clean, 1 findings or a broken contract, 77 no contract or nothing scanned
(skipped). The check is registered as the CTest test `test_seams` and its receipts as
`test_check_seams` (label `analysis`); the CI lint job runs the gate.

### check_tidy.py

Runs clang-tidy over every translation unit of `src/` and `tests/` in `build/compile_commands.json`
(default database; `--db` overrides; `--jobs` sets the parallelism - without it the default is
`min(cpu_count - 2, HARMONIA_CPU_THREADS)`, the family's CPU headroom cap: half of the machine's
logical CPUs and at most 8, or the whole-number value of `HARMONIA_CPU_THREADS` between 1 and
1024, so this lane leaves half of a shared machine to other work).
It locates clang-tidy through the newest Visual Studio installation (vswhere), so it works on
Windows. Findings are classified like `.clang-tidy` does: `clang-diagnostic-*`, `clang-analyzer-*`
and `bugprone-*` fail the run; `modernize-*`, `performance-*` and `portability-*` are counted in a
summary. The full output is written to `build/clang_tidy.log`.

### coverage.py

Needs a configure with `-DAETHER_COVERAGE=ON` (a separate build directory keeps the main build
untouched). Without `--skip-build` the script configures and builds the tree itself, in
a separate build directory, `coverage` under the main build tree by default, reusing the generator, compiler and toolchain of the main build. It
then runs the unit tests with `LLVM_PROFILE_FILE` set, merges the profiles with `llvm-profdata` and
prints the `llvm-cov report` of `src/` for every test binary that CTest lists (`--show` prints the
annotated sources instead). The LLVM tools are looked up next to the compiler first.

### check_mermaid.mjs

The diagram gate. `tools/mermaid/` pins Mermaid 13 (`package.json`, `package-lock.json`); install
it once with `npm ci` in that directory. The script parses and renders every Mermaid block of
the tracked Markdown files of the repository with Mermaid v13 and the grid layout, so a diagram
that does not render fails before it is pushed.

```text
node tools/mermaid/check_mermaid.mjs ..            # the whole repository
node tools/mermaid/check_mermaid.mjs .. --only=<file:line substring>   # a subset
node tools/mermaid/check_mermaid.mjs .. --svg=<dir>                   # also write the rendered SVGs
```

Output: one line per block (`OK` or `FAIL` with the parser message and the block's file and line),
then the counts. Exit codes: 0 clean, 1 a block failed, 2 usage or an unclosed fence. The CI lint
job runs it as the step "Mermaid diagrams (v13)"; ctest registers it as `test_mermaid` (label
`analysis`) where Node and the install exist.

## References

- **OpenPBR Surface** — Academy Software Foundation.
  <https://academysoftwarefoundation.github.io/OpenPBR/> ·
  [reference repository](https://github.com/AcademySoftwareFoundation/OpenPBR)
- **MaterialX** — specification and node library (OpenPBR node `open_pbr_surface`).
  <https://materialx.org/> · <https://github.com/AcademySoftwareFoundation/MaterialX>
- **Vulkan opacity micromaps** — `VK_KHR_opacity_micromap` (promoted from
  `VK_EXT_opacity_micromap`); the baker reproduces the reference mapping of sub-triangle indices.
