#ifndef AETHER_TYPES_SCENEDESC_HPP
#define AETHER_TYPES_SCENEDESC_HPP

#include <cstdint>
#include <limits>
#include <map>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

#include "aether/types/Math.hpp"

namespace aether {

/// An axis-aligned bounding box in object space, authored on a `MeshDesc`.
///
/// `min`/`max` are the tight corner positions of the mesh's vertex set. For OBJ
/// meshes this is produced by `tools/obj_bounds.py` from the `v` lines; for
/// analytic kinds (`Sphere`/`Box`) the consumer derives it (`[-r,r]³` /
/// `[-half,half]`) when this field is `std::nullopt`. Carried verbatim to the
/// renderers, which transform it to world space per instance (8 corners →
/// re-bound, non-uniform-scale safe) for culling and ray-reject tests.
struct Aabb {
    Vec3 min{0.0F};
    Vec3 max{0.0F};
};

/// Camera parameters parsed from a `camera` block.
///
/// The camera's placement is a plain TRS transform — exactly the same
/// representation an instance uses (translate, rotate quaternion,
/// rotate_x/y/z Euler as shorthand, scale). SceneParser only records the raw
/// transform; deriving a forward/look-at direction or view matrix from
/// `rotation` is the consumer's job (mirrors how an instance's `rotation` isn't
/// interpreted here either). `scale` is parsed for structural parity with
/// instances but has no defined meaning for a camera — consumers should ignore
/// it.
struct CameraDesc {
    std::optional<Vec3> translation;
    std::optional<Quat> rotation;                ///< slang-math order (x, y, z, w)
    std::optional<Vec3> scale;                   ///< parsed for parity with instances; unused by cameras
    std::optional<float> vfov;                   ///< vertical field of view in degrees
    std::optional<float> ev100;                  ///< physical camera EV100 override
    std::optional<float> exposureCompensationEv; ///< additional global stops; exposure multiplier 2^E
    std::optional<float> lensRadius;             ///< thin-lens aperture radius in metres; 0 or absent = pinhole
    std::optional<float> focusDistance;          ///< thin-lens focus distance in metres; positive when authored

    /// Camera-from-node (ANI8): placement follows this NH1 node's WORLD
    /// matrix, re-evaluated per animation tick through
    /// `SceneAnimator::evaluateCamera` (position = world translation,
    /// rotation = the column-normalized world basis - camera-node scale is
    /// ignored, exactly like the DQS rigid projection). Validated against the
    /// `[[node]]` list at parse time. The section's own translate/rotate stay
    /// the static fallback / authored preview and are parsed regardless.
    std::optional<std::string> nodeId;
};

/// A declared mesh — pure geometry, carrying **no transform and no material**.
///
/// A mesh is described in object/local space. World placement is the job of one
/// or more `InstanceDesc` blocks that reference the mesh by name. Listing each
/// unique mesh once (like `material_libraries`) lets the consumer import / upload
/// / accelerate it a single time and instance it many times.
///
/// Material assignment lives on the instance, not the mesh: the same mesh can be
/// placed twice with different materials (e.g. a parameter sweep).
struct MeshDesc {
    enum class Kind : std::uint8_t {
        Object, ///< Wavefront OBJ (`objPath`)
        Sphere, ///< analytic / procedural sphere (`sphereRadius`)
        Box,    ///< procedural box (`boxHalf` half-extents)
    };

    Kind kind = Kind::Object;
    std::string name;          ///< unique name referenced by [[instance]] blocks
    std::string objPath;       ///< Object: OBJ path (relative to scene dir)
    float sphereRadius = 0.0F; ///< Sphere: radius
    Vec3 boxHalf{0.0F};        ///< Box: half-extents
    /// Object-space AABB. Optional: when absent the renderer derives it from the
    /// geometry (vertex scan for OBJ; trivially for Sphere/Box). Authoring it
    /// (via `tools/obj_bounds.py`) avoids the load-time vertex scan and lets the
    /// scene declare a hand-tuned coarse volume.
    std::optional<Aabb> bounds;
    /// Per-group opacity-micromap references: OBJ group name → `.micromap.toml`
    /// path (relative to the scene dir). A BLAS is built once per group, so the
    /// baked OMM (itself the product of the group's UVs × a material's
    /// `map_geometry_opacity`) attaches at mesh scope, not per instance. Groups without an
    /// entry have no OMM (treated fully opaque by the RT traversal). Consumers
    /// fail fast if a referenced OMM cannot be built (no opaque fallback — a
    /// cutout is not an image-identical absent-branch).
    std::unordered_map<std::string, std::string> opacityMicromaps;
};

/// A placed instance of a declared mesh.
///
/// `meshName` resolves against the `SceneDesc::meshes` list. The TRS places the
/// mesh (glTF T × R × S convention). `materialName` overrides the whole mesh's
/// material; `groupMaterials` overrides it per OBJ sub-mesh, keyed by the
/// sub-mesh's `usemtl` material name or its `o`/`g` group name (the `usemtl`
/// key wins when both are present, so a multi-material OBJ stays assignable
/// even when its sub-meshes share one object name).
struct InstanceDesc {
    std::string meshName; ///< references a MeshDesc::name

    Vec3 translation{0.0F};
    Quat rotation{0.0F, 0.0F, 0.0F, 1.0F}; ///< identity, slang-math order (x, y, z, w)
    Vec3 scale{1.0F};

    std::string materialName; ///< whole-mesh material override (usemtl name)
    /// Per-sub-mesh material overrides: OBJ `usemtl` material name or `o`/`g`
    /// group name → material name.
    std::unordered_map<std::string, std::string> groupMaterials;
    /// Opaque primary-camera-ray black holdout; secondary and shadow rays still intersect it.
    bool matte = false;
};

/// A scene-graph node: a named, optionally parented TRS placement.
///
/// Authoring-layer data (NH1): the parser validates the graph (duplicate id,
/// unknown parent, cycle) and compounds parent transforms down the tree,
/// emitting fully resolved world-space `InstanceDesc`s - the SAME flat list
/// the renderers consume today. `SceneDesc::instances` is the resolved output
/// for placement and `SceneDesc::nodeWorlds` (ANI4) carries the world matrix of
/// EVERY node (meshed and grouping); `nodes` carries the hierarchy as authored (local TRS), so
/// animation/authoring tooling can address nodes by `id`. A node without a
/// `meshName` is a pure transform/grouping node: it places nothing itself but
/// compounds into its children's world transforms.
struct NodeDesc {
    std::string id;     ///< unique within the scene; addressed by child `parent` refs
    std::string parent; ///< parent node id; empty = root

    Vec3 translation{0.0F};
    Quat rotation{0.0F, 0.0F, 0.0F, 1.0F}; ///< identity, slang-math order (x, y, z, w)
    Vec3 scale{1.0F};

    std::string meshName; ///< references a MeshDesc::name; empty = grouping node
    /// Material bindings, exactly the instance semantics: `material` overrides
    /// the whole mesh, `groupMaterials` overrides per OBJ sub-mesh (`usemtl`
    /// material name or `o`/`g` group name).
    std::string materialName;
    std::unordered_map<std::string, std::string> groupMaterials;
    /// Per-node opaque primary-ray holdout, copied to its resolved instance.
    bool matte = false;

    /// META2 - agent-legible hierarchy context: what this node and its subtree
    /// ARE (prose, e.g. "left arm of the shaderball rig; children are its
    /// joints"). Pure AI context - the renderer never reads it, and it never
    /// affects the resolved flat instance list. Empty = not authored.
    std::string description;
    /// META2 - optional categorization keywords for the node/subtree (e.g.
    /// ["arm", "kinematic"]). Pure AI context, like `description` - the
    /// renderer never reads it. Empty = not authored.
    std::vector<std::string> tags;
};

/// ANI4 - a skin binding: deforms the mesh placed by node `nodeId` with
/// linear/dual-quaternion blending over `joints` (joint = any NH1 node id; the
/// bone hierarchy IS the node graph, and joints animate through the ordinary
/// ANI1 `[[animation]]` tracks).
///
/// All matrix data is row-major `mul(M, v)` (the family convention):
/// - `inverseBind[j]` (16 floats): inverse of joint j's WORLD transform at the
///   authored bind pose (world-space binds; matrices stored flat, row-major).
/// - `boneIndices` / `boneWeights`: 4 entries per VERTEX of the node's mesh, in
///   the imported vertex order (validated against the mesh at bind time, not at
///   parse time). Weights are non-negative; they are renormalized at evaluation
///   when their sum is positive (the glTF rule).
struct SkinDesc {
    std::string nodeId;                     ///< the skinned (meshed) node - unique per scene
    std::vector<std::string> joints;        ///< joint node ids (validated against the node graph)
    std::vector<float> inverseBind;         ///< 16 floats x joints.size(), row-major
    std::vector<std::uint32_t> boneIndices; ///< 4 x vertexCount
    std::vector<float> boneWeights;         ///< 4 x vertexCount

    /// Blend mode (ANI4-DQS), authored as `blend = "lbs" | "dqs"`:
    /// `Lbs` - linear blend skinning (the default; matrix blend, preserves
    ///   scale/shear but loses volume under rotation blends - "candy wrapper");
    /// `Dqs` - dual-quaternion skinning (Kavan et al. 2008; rigid-by-design:
    ///   each joint matrix is projected to rotation + translation, so SCALE IS
    ///   DROPPED - correct rotation blends, wrong for squash/stretch rigs).
    enum class Blend : std::uint8_t { Lbs, Dqs };
    Blend blend = Blend::Lbs;
};

/// ANI5 - one morph target (blendshape / shape key): a per-vertex POSITION
/// delta over `meshName`'s imported vertices (one row per vertex, in the same
/// import-order concatenation rule as `[[skin]]` rows - validated against the
/// mesh at bind time via `validateMorphVertexCounts`, not at parse time).
///
/// Normals are NOT re-derived from the deformed positions (documented v1
/// contract, matched by the renderer kernel): POSITION-only morphs, exactly
/// what facial animation / shape keys need. Deltas are arbitrary finite floats
/// (a target may push outward or inward); the live weight lives in the
/// parallel `SceneDesc::morphWeights` vector - authored initial value from the
/// block's `weight` key (default 0), overwritten per evaluation by ANI1 tracks
/// authored as `target = "morphs/<meshName>/<name>"`.
struct MorphTarget {
    std::string meshName; ///< references a MeshDesc::name (object/box meshes only)
    std::string name;     ///< target name, unique per mesh
    std::vector<Vec3> deltas;
};

/// One keyframed animation track (ANI1): a timed float sequence driving one
/// addressable node parameter — the whole parameter, or ONE of its scalar
/// components.
///
/// `target` is authored as `nodes/<id>/<parameter>` or, for a component
/// target, `nodes/<id>/<parameter>/<component>`; the parser resolves it
/// against the `[[node]]` list into `nodeIndex` + `parameter` +
/// `componentIndex` (an unknown node, parameter or component is a parse
/// error). Component names: translation/scale drive `x|y|z`, rotation drives
/// `x|y|z|w` (slang-math order). `times` are strictly ascending and finite;
/// `values` are the flat key values — `arity` floats per key, with the arity
/// and the value policies defined by the target-binding registry
/// (`aether::kAnimationTargetBindings`: translation 3, rotation 4 in
/// slang-math (x, y, z, w) order, scale 3; every component row arity 1). For
/// `Interpolation::CubicSpline` each key carries glTF CUBICSPLINE layout —
/// `inTangent`, `value`, `outTangent` — so `3 * arity` floats per key.
/// Samples default to clamping to `[times.front, times.back]` (`extrapolation =
/// "clamp"`); `"loop"` and `"pingpong"` wrap/fold time into the key span before
/// sampling (a single-key track is constant in every mode). The evaluation APIs are
/// `aether::SceneAnimator::evaluate` (seconds) and
/// `aether::SceneAnimator::evaluateAtTick` (ticks over the scene's clock).
struct AnimationTrack {
    /// The node parameter this track drives (the registry row is keyed by it).
    /// ANI5: `MorphWeight` is the morph-target weight - addressed through the
    /// `morphs/<mesh>/<name>` grammar (NOT as a node parameter), arity 1, and
    /// applied to `SceneDesc::morphWeights[nodeIndex]` (the field is repurposed
    /// as the morph index for such tracks) instead of a node TRS.
    enum class Parameter : std::uint8_t {
        Translation, ///< `translation` - arity 3 (or one of its x|y|z components)
        Rotation,    ///< `rotation` - arity 4 (or one of its x|y|z|w components), slang-math order
        Scale,       ///< `scale` - arity 3 (or one of its x|y|z components)
        MorphWeight, ///< ANI5 morph-target weight (arity 1; `morphs/<mesh>/<name>` tracks)
    };

    /// `componentIndex` of a whole-parameter track (the registry's
    /// whole-parameter rows carry it too). Component tracks carry the
    /// zero-based component instead: translation/scale 0..2 = x..z, rotation
    /// 0..3 = x..w.
    static constexpr std::uint8_t kNoComponent = 0xFF;

    /// Key interpolation, glTF 2.0 sampler semantics (1:1).
    enum class Interpolation : std::uint8_t {
        Step,        ///< hold the last key with time <= t
        Linear,      ///< component lerp; the rotation binding slerps (shortest arc)
        CubicSpline, ///< per-key in/out tangents, Hermite basis h00/h10/h01/h11
    };

    /// Time mapping outside `[times.front, times.back]` (applied before key
    /// lookup, so it is independent of the interpolation mode).
    enum class Extrapolation : std::uint8_t {
        Clamp,    ///< hold the endpoint key value outside the key span (default)
        Loop,     ///< repeat cyclically: wrap into [first, last), span = last - first
        PingPong, ///< alternate forward and backward cycles of period 2 * span
    };

    Extrapolation extrapolation = Extrapolation::Clamp; ///< default when the TOML omits it

    std::string target; ///< as authored: "nodes/<id>/<parameter>"

    /// Resolved binding: the `[[node]]` this track drives (index into
    /// `SceneDesc::nodes`) and which of its TRS parameters — plus, for a
    /// component target, which scalar component (`kNoComponent` for a
    /// whole-parameter track). Resolved at parse time so evaluation never
    /// touches strings.
    std::size_t nodeIndex = std::numeric_limits<std::size_t>::max();
    Parameter parameter = Parameter::Translation;
    std::uint8_t componentIndex = kNoComponent;

    Interpolation interpolation = Interpolation::Linear; ///< default when the TOML omits it

    std::vector<float> times;  ///< key times: finite, strictly ascending
    std::vector<float> values; ///< flat key values (layout per the struct comment)
};

/// Authored bounds for one linked file: the plain `Aabb` corner pair extended
/// by the frame the box is expressed in and the orientation that resolves it.
/// Kept separate from `Aabb` (which stays a pure min/max pair on `MeshDesc`,
/// untouched for its consumers): a meta summary names *where* the box lives,
/// not just its corners, so an agent can derive the world AABB from the
/// instance TRS without opening the linked file.
struct LinkBounds {
    Vec3 min{0.0F};
    Vec3 max{0.0F};
    /// Coordinate frame of `min`/`max`: `"object"` (default — the linked
    /// file's own space) or `"world"` (scene space).
    std::string frame = "object";
    /// Orientation (slang-math order x, y, z, w) resolving the object-frame
    /// AABB into the frame above; identity = axis-aligned in that frame.
    Quat orientation{0.0F, 0.0F, 0.0F, 1.0F};
};

/// Per-linked-file summary: tells an AI agent what the file contains
/// without opening it. The consumer is an AI agent assembling scenes.
struct LinkMeta {
    std::string kind;                 ///< "material-library" | "mesh" | "env" | "micromap" | "scene"
    std::string description;          ///< agent-readable prose (e.g. "Suzanne — glossy ceramic")
    std::optional<LinkBounds> bounds; ///< AABB + frame/orientation (see `LinkBounds`)
    std::uint32_t triangles = 0;
    /// Content count: how many groups (OBJ groups/objects, material slots) the
    /// linked file holds — a size hint readable without opening the file.
    std::uint32_t groups = 0;
    std::vector<std::string> materials; ///< flat name list
    /// Optional per-material one-liners, keyed by material name (authored as the
    /// `material_descriptions` string table in the link summary). Pure AI context.
    std::map<std::string, std::string> materialDescriptions;
};

/// Optional agent-legible metadata, authored directly in the scene TOML.
/// Pure AI context - the renderer never reads it. Helps agents understand
/// and assemble scenes without opening every linked file.
struct SceneMeta {
    std::string schema = "aether-scene";
    std::uint32_t version = 1;
    std::string model = "openpbr";
    std::string title;
    std::string description;
    std::string units = "m";
    std::string generator;
    /// META2 - assembly hint for agents: prose describing how the scene fits
    /// together (what the parts are and how they connect). Pure AI context -
    /// the renderer never reads it, and it never affects the resolved flat
    /// instance list. Empty = not authored.
    std::string assembly;
    /// Per-linked-file summaries, keyed by the relative path used in the TOML.
    std::map<std::string, LinkMeta> links;
};

/// An analytic light (`[[light]]`): an idealized emitter described by
/// parameters, not by geometry.
///
/// PLACEMENT is the shared TRS vocabulary of the camera block: `translation`
/// plus `rotation`. Lights have no scale (the parser rejects `scale`); a
/// rectangular light is sized by its half extents. LOCAL AXES: local -Z is the
/// emission axis of every type — the same convention as the camera's forward
/// and as Blender and USD lights. A rectangular light lies in the local XY
/// plane (emitting toward -Z, one-sided), a spot light's cone opens around -Z,
/// and a directional light travels along -Z.
///
/// EMISSION is `color * intensity`: `color` is a linear RGB chromaticity (each
/// component at least 0) in `colorSpace`, and `intensity` is the photometric
/// quantity of the emitter as if the color were white, in `unit`. The unit
/// follows the type, because the natural photometric quantity does:
///   point, spot      candela (luminous intensity) or lumen (luminous flux of
///                    the isotropic emitter; a spot light's lumen value is the
///                    flux it would emit without its cone)
///   rect             nit (cd/m², luminance of the emitting surface)
///   directional      lux (lm/m², illuminance on a surface facing the light)
///
/// The scene environment (`[render] environment_map` and
/// `environment_unit_nits`) is the sky; there is no sky light type.
struct LightDesc {
    enum class Type : std::uint8_t { Point, Spot, Rect, Directional };
    enum class Unit : std::uint8_t { Candela, Lumen, Nit, Lux };

    Type type = Type::Point;
    std::string name;                      ///< unique within the scene
    Vec3 translation{0.0F};                ///< world position (metres)
    Quat rotation{0.0F, 0.0F, 0.0F, 1.0F}; ///< world rotation, slang-math order (x, y, z, w)
    Vec3 color{1.0F};                      ///< linear RGB chromaticity in `colorSpace`
    float intensity = 0.0F;                ///< photometric, in `unit`, above 0
    Unit unit = Unit::Candela;
    std::string colorSpace = "lin_rec709_scene"; ///< "lin_rec709_scene" | "lin_rec2020_scene"
    float range = 0.0F;      ///< point, spot: distance in metres beyond which the light is off; 0 = none
    float halfWidth = 0.0F;  ///< rect: half extent along the local X axis (metres)
    float halfHeight = 0.0F; ///< rect: half extent along the local Y axis (metres)
    float innerAngle = 0.0F; ///< spot: half angle in degrees up to which the emission is full
    float outerAngle = 0.0F; ///< spot: half angle in degrees at which the emission reaches zero
};

/// Presentation-stage toggles requested by `[render]` (`stages.accumulation`,
/// `stages.denoiser`, `stages.tonemapper` and the flat `enable_*_stage` keys,
/// merged from a referenced render preset first and the inline section on
/// top). Each field is absent when not authored; within one table `stages.*`
/// overrides the flat `enable_*_stage` key. Aether records the request only:
/// what a stage is and whether a consumer honors it is the consumer's decision.
struct RenderStagesDesc {
    std::optional<bool> accumulation;
    std::optional<bool> denoiser;
    std::optional<bool> tonemapper;
};

/// Fully parsed `.scene.toml` file — pure CPU data, no GPU/renderer types.
///
/// References (mtllibs, OBJ paths, env map) are recorded as relative paths; the
/// consumer resolves and loads them. The tonemapper and post-tonemap renderer
/// are carried as raw keyword tokens — mapping them to renderer modes is a
/// Harmonia / renderer concern, not file-format data. `renderStages` likewise
/// carries the authored presentation-stage toggles as data only.
struct SceneDesc {
    CameraDesc camera;

    std::optional<std::uint32_t> spp;      ///< samples per pixel
    std::optional<std::uint32_t> maxDepth; ///< maximum ray bounce depth
    std::optional<float> envUnitNits;      ///< cd/m² per unit EXR value
    std::optional<std::string> envMapFile; ///< equirect EXR IBL path (relative)
    /// Environment-map/local direction to world rotation, xyzw; absent = identity.
    std::optional<Quat> environmentRotation;
    std::optional<std::string> tonemapper;          ///< raw `tonemapper` token (e.g. "agx")
    std::optional<std::string> postTonemapRenderer; ///< raw `renderer` token (e.g. "green_screen")
    /// Raw `working_color_space` token from [render]
    /// ("lin_rec2020_scene" | "lin_rec709_scene" — always linear).
    /// The scene-referred working color space all assets are converted into;
    /// absent means the consumer's default (rec2020).
    std::optional<std::string> workingColorSpace;
    RenderStagesDesc renderStages; ///< [render] presentation-stage toggles; interpretation is the consumer's

    /// Distance haze ([haze]): an opt-in medium between the camera and the
    /// scene. `hazeDensity` is the extinction coefficient per metre at height
    /// zero; the coefficient falls exponentially with height and has dropped
    /// to 1/e at `hazeHeight` metres above it. Absent = no haze. A scene
    /// that gives one of the two gives both.
    std::optional<float> hazeDensity;
    std::optional<float> hazeHeight;

    std::optional<SceneMeta> meta; ///< agent-legible [meta] block (optional)

    std::map<std::string, LinkMeta> links; ///< [meta.link] summaries keyed by relative path

    std::vector<std::string> mtllibs; ///< referenced .materials.toml libraries (relative paths)
    std::vector<MeshDesc> meshes;     ///< declared meshes, deduplicated by name
    /// Authoring hierarchy (NH1), in declaration order. Resolved by the parser:
    /// nodes with a mesh are appended to `instances` with their compounded
    /// world-space TRS (depth-first, parents before children). Empty unless the
    /// scene declares `[[node]]` entries — node-free scenes are unaffected.
    std::vector<NodeDesc> nodes;
    /// ANI4 - derived node world transforms, filled by `resolveNodes` alongside
    /// `instances` (one row-major `mul(M, v)` matrix per node, in declaration
    /// order - meshed AND grouping nodes). This is how the skin evaluation and
    /// any tooling read the compounded hierarchy; `SceneAnimator::evaluate`
    /// refreshes it with the stamped TRS, exactly like `instances`.
    std::vector<Mat4> nodeWorlds;
    /// Keyframed animation tracks (ANI1), in declaration order. Empty unless
    /// the scene declares `[[animation]]` entries — animation-free scenes are
    /// unaffected. A parsed scene keeps `instances` resolved at the authored
    /// node TRS; `SceneAnimator::evaluate(scene, t)` returns the scene with
    /// every track sampled at t and the compounding re-run (the renderers'
    /// per-frame entry point — keyframes never leave Aether).
    std::vector<AnimationTrack> animations;
    /// The animation clock rate in ticks per second (ANI2). Authored as
    /// `[animation_clock] fps = <positive number>`; the parser enforces a
    /// positive value whenever it is present and requires it whenever
    /// `animations` is non-empty (a scene with tracks and no clock is a parse
    /// error). Authoritative exactly when `!animations.empty()`; for an
    /// animation-free scene the field is inert (the default keeps it a valid
    /// divisor). `SceneAnimator::evaluateAtTick` advances time as
    /// `seconds = tick / animationFps` — a deterministic, tick-based clock
    /// independent of the render rate.
    double animationFps = 30.0;
    std::vector<InstanceDesc> instances; ///< placed instances, in declaration order
    /// Analytic lights (optional; `[[light]]` entries, declaration order), in
    /// world space. Empty unless the scene declares lights — light-free scenes
    /// are unaffected.
    std::vector<LightDesc> lights;
    /// ANI4 - skin bindings (optional; `[[skin]]` entries, declaration order).
    /// Parsed against the completed node graph; consumed by
    /// `SceneAnimator::evaluateSkins` + `deformSkinLbs` (the CPU reference).
    /// Empty unless the scene declares `[[skin]]` - skin-free scenes unaffected.
    std::vector<SkinDesc> skins;
    /// ANI5 - morph targets (optional; `[[morph]]` entries, declaration order),
    /// consumed by `SceneAnimator::evaluateMorphWeights` + `deformMorphs`.
    std::vector<MorphTarget> morphs;
    /// ANI5 - live weights parallel to `morphs` (the parse-time `weight` key's
    /// initial value, default 0; `morphs/<mesh>/<name>` tracks overwrite the
    /// entry on every evaluation). Kept parallel by construction - resize the
    /// two together.
    std::vector<float> morphWeights;
};

} // namespace aether
#endif // AETHER_TYPES_SCENEDESC_HPP
