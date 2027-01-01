#ifndef AETHER_FORMAT_SCENEPARSER_HPP
#define AETHER_FORMAT_SCENEPARSER_HPP

#include <filesystem>
#include <optional>
#include <string>

#include "aether/types/SceneDesc.hpp"

namespace aether {

/// Parses a `<name>.scene.toml` scene-definition file into an `aether::SceneDesc`.
///
/// FORMAT OVERVIEW
/// ───────────────
/// TOML document with full-word keys (chosen for human + agent clarity). Asset
/// paths (material_libraries, mesh `path`, environment_map) are recorded
/// **relative**, exactly as written; the consumer resolves them against its
/// asset directory.
///
///   material_libraries = ["name.materials.toml", ...]  # single string also ok
///
///   [render]        samples_per_pixel, max_depth, environment_map,
///                   environment_unit_nits, environment_rotation ([qx,qy,qz,qw],
///                   environment-map/local direction to world; normalized; absent = identity),
///                   working_color_space ("lin_rec2020_scene" | "lin_rec709_scene"),
///                   stages.{accumulation,denoiser,tonemapper} and flat
///                   enable_{accumulation,denoiser,tonemapper}_stage (booleans;
///                   recorded as renderStages, interpreted by the consumer)
///   [camera]        translate, rotate ([qx,qy,qz,qw]), rotate_x, rotate_y, rotate_z,
///                   scale, vertical_field_of_view, ev100   (rotate wins over Euler;
///                   Euler composed XYZ: q = qz * qy * qx). The camera's placement is
///                   a plain TRS transform — the *same* shared keys and semantics as an
///                   instance block (see below); SceneParser does not derive a look-at
///                   direction or view matrix, that is the consumer's job. `scale` is
///                   parsed for parity with instances but has no defined camera meaning.
///   [tonemap]       tonemapper   (raw keyword token, e.g. "agx")
///   [post_tonemap]   renderer     (raw keyword token, e.g. "green_screen")
///   [haze]          density (extinction per metre at height zero, >= 0) and
///                   height (metres above that level at which it has fallen to
///                   1/e, > 0). Both or neither.
///
/// REFERENCE + OVERRIDE
/// ────────────────────
/// Each of the five settings sections ([render], [camera], [tonemap],
/// [post_tonemap], [haze]) may carry a
///   reference = "presets/<name>.<group>.toml"
/// key pointing at a standalone preset file (top-level keys, same shape as the
/// inline section). The referenced file is applied first as a base, then any
/// inline keys override it ("local wins"). Identical settings shared across
/// scenes therefore live in a single deduplicated preset file. References are
/// searched in the scene file's directory first and then in the assets
/// directory passed to the three-argument overload (the two existing overloads
/// pass an empty assets directory, so they search the scene file's directory
/// only). A reference found in no searched directory or not valid TOML fails
/// the parse — never an inline-only fallback.
///
/// GEOMETRY: meshes + instances (instancing model)
/// ───────────────────────────────────────────────
/// Geometry is declared as reusable **meshes** (listed once, like
/// `material_libraries`) and placed as **instances** that reference a mesh by
/// name. A mesh carries only object-space geometry — no transform, no material.
/// An instance carries the placement TRS and the material assignment. This lets
/// the consumer import / upload / accelerate each unique mesh a single time and
/// instance it many times (true GPU instancing).
///
///   [[mesh]]   ordered array of unique mesh declarations
///     shared:    name = "..."   (unique; referenced by instances)
///     object:    path = "mesh.obj"          (default when `path` is given)
///     box:       type = "box", half_extents = [hx,hy,hz]
///     sphere:    type = "sphere", radius = r
///
///   [[instance]]   ordered array of placed instances
///     mesh = "name"                        (references a [[mesh]] name)
///     material = "Mat"                     (whole-mesh override)
///       or
///     materials = { Group = "Mat", ... }   (per-OBJ-group overrides)
///     matte = true                          (opaque primary-ray black holdout)
///     translate, rotate ([qx,qy,qz,qw]), rotate_x, rotate_y, rotate_z,
///     scale (number or [x,y,z])   (rotate wins over Euler; XYZ order)
///
/// NODE GRAPH (optional hierarchy, NH1)
/// ────────────────────────────────────
///   [[node]]   optional ordered array of scene-graph nodes
///     id = "..."                           (required, unique; child `parent`
///                                          refs address nodes by it)
///     parent = "..."                       (optional; absent/empty = root)
///     translate, rotate, rotate_x/y/z, scale   (the same shared TRS keys as
///                                          an instance block; same semantics)
///     mesh = "name"                        (optional; absent = pure grouping
///                                          node that places nothing itself)
///     material / materials                 (optional, exactly the instance
///                                          material bindings)
///     matte = true                          (optional opaque primary-ray holdout)
///
/// Resolution: the parser validates the graph — duplicate node id, unknown
/// parent id, or a parent cycle are parse ERRORS naming the offending id
/// (reported through the std::string* overload below; parse() then returns
/// nullopt) — and compounds parent * child TRS depth-first, following the
/// instance convention (T × R × S; world = parent_world * local, so the child
/// translation is rotated and scaled into the parent frame). Every node with
/// a mesh becomes one flat instance with its world-space TRS; several nodes
/// may reference the same mesh (instanced subtrees). COEXISTENCE: flat
/// [[instance]] blocks always parse exactly as before and remain first in
/// SceneDesc::instances (declaration order); node-derived instances are
/// appended after them, depth-first with children in declaration order. A
/// node-free scene resolves to the identical flat instance list as before.
///
/// ANIMATION (optional keyframed channels, ANI1 + tick clock ANI2)
/// ────────────────────────────────────────────────────────────────────────
///   [animation_clock]  optional tick-clock table (REQUIRED when any
///                      [[animation]] track exists — a scene with tracks and
///                      no clock, or a non-positive clock, is a parse error)
///     fps = 30          (positive ticks-per-second; the deterministic
///                       animation time base, independent of the render rate)
///
///   [[animation]]   optional ordered array of keyframed tracks
///     target = "nodes/<id>/<parameter>"  (required; `parameter` is
///                translation | rotation | scale, optionally extended to a
///                scalar COMPONENT target "nodes/<id>/<parameter>/<component>"
///                — translation/scale components x|y|z, rotation components
///                x|y|z|w (x, y, z, w order); an unknown node, parameter or
///                component is a parse error, and the node id must name a
///                [[node]] entry)
///     interpolation = "step" | "linear" | "cubic_spline"
///     extrapolation = "clamp" | "loop" | "pingpong"     # optional, default "clamp"
///                                     (optional, default "linear"; glTF 2.0
///                                     sampler semantics, 1:1)
///     times  = [ ... ]               (finite, strictly ascending)
///     values = [ ... ]               (flat floats; `arity` per key — 3 for
///                translation and scale, 4 for rotation (x,y,z,w), 1 for a
///                component target; a cubic_spline track carries 3x that per
///                key: inTangent, value, outTangent)
///
/// The parsed track binds to its `[[node]]` by id (stored as a node index —
/// unknown node, unknown parameter or component, unknown interpolation token,
/// non-finite values, non-ascending times, wrong value arity, or an empty
/// track is a parse ERROR naming the target). Component tracks drive ONE TRS
/// scalar with the same policies as their parent parameter; a rotation
/// component write renormalizes the whole quaternion. Validity at evaluation:
/// samples default to clamping to [times.front, times.back] (extrapolation loop/pingpong wrap time); rotation
/// keys are normalized at load and every sampled quaternion renormalized
/// (linear rotation blends as shortest-arc slerp); scale components floor
/// away from zero. EVALUATION IS AETHER-SIDE — the renderers advance the
/// clock and call aether::SceneAnimator::evaluate(scene, t) (seconds), or
/// evaluateAtTick(scene, tick) over the [animation_clock] fps clock
/// (seconds = tick / fps — the deterministic tick-based time base), which
/// samples every track, writes the node-local TRS and re-runs the node-graph
/// compounding, and returns the fully resolved flat instance list; they never
/// see keyframes. Scenes without [[animation]] parse and evaluate exactly as
/// before.
///
/// LIGHTS (optional world-space analytic emitters)
/// ─────────────────────────────────────────────
///   [[light]]   optional ordered array of analytic lights
///     name = "..."                        (required, unique in the scene)
///     type = "point" | "spot" | "rect" | "directional"   (required)
///     translate, rotate ([qx,qy,qz,qw]), rotate_x/y/z   (the camera block's
///                  placement keys; a light has no scale - `scale` is rejected.
///                  Local -Z is the emission axis of every type)
///     color = [r, g, b]                   (optional, default white: a linear RGB
///                  chromaticity, each component finite and >= 0)
///     color_space = "lin_rec709_scene" | "lin_rec2020_scene"   (optional)
///     intensity = <finite number above 0> (required, photometric)
///     unit = "candela" | "lumen"           (point, spot)
///         | "nit"                          (rect)
///         | "lux"                          (directional)      (required)
///     range = <metres, >= 0>               (point, spot; optional, 0 = none)
///     inner_angle / outer_angle = <degrees>  (spot; required half angles from
///                  the axis, 0 <= inner <= outer <= 90, outer > 0)
///     half_extents = [hx, hy]              (rect; required, each > 0, along
///                  the local X and Y axes)
///
/// Emission is color * intensity; the intensity is the photometric quantity of
/// the emitter as if the color were white. Every value is validated: an
/// unknown type, unit or color space, a unit that does not fit the type, a
/// missing required key, a duplicate name, a negative, zero-intensity or
/// non-finite value, a scale, and a key of another type are parse ERRORS
/// naming the light (parse() returns nullopt). A scene without [[light]]
/// parses exactly as before. The environment ([render] environment_map,
/// environment_unit_nits) is the sky; there is no sky light type.
///
/// Transform composition follows the glTF convention: T × R × S.
/// Unknown keys / mesh types are silently ignored.
///
/// SceneParser is renderer-agnostic: it neither loads referenced material
/// libraries / OBJ files nor uploads anything to the GPU. It only records what
/// the file declares.
class SceneParser {
  public:
    /// Parse @p sceneFile into a SceneDesc.
    /// Returns std::nullopt when the file cannot be opened or is not valid TOML, or when a
    /// structural validation rejects the description (the two-argument form names the reason).
    [[nodiscard]] static std::optional<SceneDesc> parse(const std::filesystem::path& sceneFile);

    /// As parse(), additionally reporting the reason for a rejection in @p errorMessage: a file
    /// that cannot be opened or is not valid TOML (`TOML syntax error: ` with the parser's
    /// description); a missing, non-string or malformed `reference` preset (naming the reference,
    /// the section and the searched directories); node-graph errors: duplicate node id, unknown
    /// parent, cycle, each naming the offending node id; animation errors: malformed target,
    /// unknown node / parameter, unknown interpolation, non-finite values, non-ascending times,
    /// wrong value arity, each naming the track's target; section validation errors such as
    /// `[haze]` and `[render] environment_rotation`, each naming the section. The message is
    /// overwritten on every call that returns std::nullopt. This overload and the one-argument
    /// overload search `reference` presets only in the scene file's directory.
    [[nodiscard]] static std::optional<SceneDesc> parse(const std::filesystem::path& sceneFile,
                                                        std::string* errorMessage);

    /// As parse(sceneFile, errorMessage), searching `reference` presets of all five settings
    /// sections in the scene file's directory first and then in @p assetsDir. When @p assetsDir
    /// is empty, only the scene file's directory is searched. A reference found in neither
    /// directory, or that is not valid TOML, returns std::nullopt and writes a message naming
    /// the reference, the section and the searched directories to @p errorMessage (when non-null).
    [[nodiscard]] static std::optional<SceneDesc>
    parse(const std::filesystem::path& sceneFile, const std::filesystem::path& assetsDir, std::string* errorMessage);
};

} // namespace aether
#endif // AETHER_FORMAT_SCENEPARSER_HPP
