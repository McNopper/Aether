#ifndef AETHER_TYPES_MATERIALDESC_HPP
#define AETHER_TYPES_MATERIALDESC_HPP

#include <cstdint>
#include <string>
#include <vector>

#include "aether/types/Math.hpp"
#include "aether/types/TextureColorSpace.hpp"
#include "aether/types/TextureSampling.hpp"

namespace aether {

/// Declared input color space for a material's color-valued parameters and
/// color textures. Tokens are ColorInterop interop IDs; values are always
/// linear (only textures may additionally be sRGB-encoded):
///   colorspace = "lin_rec709_scene" | "lin_rec2020_scene" | "lin_ap1_scene"
/// Aether records this but does **not** convert; the consumer (Harmonia /
/// renderer) converts to its working color space on load.
///
/// One material = one color space: every color value and every color texture
/// of a material share the primaries declared here. Mixing gamuts within a
/// material is invalid (texture encodings like sRGB OETF are fine — only the
/// primaries must match). Data maps carry no primaries and are exempt.
enum class MaterialColorSpace : std::uint8_t {
    LinRec709 = 0, ///< "lin_rec709_scene"  — default, convert on load
    LinRec2020,    ///< "lin_rec2020_scene"
    LinAcesCg,     ///< "lin_ap1_scene" — ACEScg AP1, ACES D60 white
};

/// A texture map reference: file path (relative to the material-library directory) plus the
/// source color space (ColorInterop interop ID) the consumer must decode from, and the map's
/// sampling metadata.
///
/// The metadata is format-level like the color space, never an OpenPBR input: it says how the
/// map is looked up, not what the input's value is. Every key is `map_X` + the suffix shown;
/// the defaults are the identity lookup (the mesh texture coordinates, sampled as before these
/// keys existed). Aether records the values verbatim; the consumer applies them.
struct TextureRef {
    std::string path;
    TextureColorSpace colorSpace = TextureColorSpace::SrgbRec709Scene;

    // ── UV transform (Blender Mapping semantics): p' = translation + Rot(rotation) * (scale * p) ──
    Vec2 uvScale{1.0F, 1.0F};       ///< `map_X_uv_scale`, default [1, 1]
    float uvRotation = 0.0F;        ///< `map_X_uv_rotation`, degrees, counter-clockwise in UV space, default 0
    Vec2 uvTranslation{0.0F, 0.0F}; ///< `map_X_uv_translation`, default [0, 0]

    // ── sampling ──
    TextureWrap wrapU = TextureWrap::Repeat;      ///< `map_X_wrap_u`, default "repeat"
    TextureWrap wrapV = TextureWrap::Repeat;      ///< `map_X_wrap_v`, default "repeat"
    TextureFilter filter = TextureFilter::Linear; ///< `map_X_filter`, default "linear"

    // ── projection: where the texture coordinates come from, before the UV transform ──
    /// `map_X_projection`, default "uv". The other three are Blender's Image Texture node projections
    /// in the object space of the instance (Aether README, Texture metadata); a Blender material's
    /// `projection_blend` other than 0 has no key and is refused by the exporter.
    TextureProjection projection = TextureProjection::UV;

    [[nodiscard]] bool empty() const noexcept { return path.empty(); }
};

/// OpenPBR Surface stores its lengths in centimetres and the thin-film thickness in micrometres
/// (OpenPBR Surface 1.1.2, Parameter reference); the distances are world-space. Aether stores them
/// verbatim. A consumer that works in metres and nanometres converts when it loads a material,
/// exactly as it converts color spaces.
inline constexpr float kMetresPerOpenPbrLength = 0.01F;          ///< subsurface_radius, transmission_depth
inline constexpr float kNanometresPerOpenPbrThickness = 1000.0F; ///< thin_film_thickness

/// Parsed OpenPBR Surface v1.1.2 material - pure CPU data, no GPU types.
///
/// Every material parameter field is an OpenPBR Surface 1.1.2 input with its OpenPBR name, type,
/// default and unit; the specification's Parameter reference is the contract. The non-parameter
/// fields (`model`, `inputColorSpace`, `description`, `tags` and the texture maps) are library
/// metadata and never affect shading as OpenPBR inputs (`description` and `tags` are pure agent
/// context, like SceneMeta).
///
/// Color-valued fields (base_color, specular_color, …) are stored in the space
/// declared by `inputColorSpace`; non-color data (subsurface_radius_scale,
/// transmission_scatter) is never color-converted by the consumer.
///
/// A default-constructed MaterialDesc is the OpenPBR default material: a diffuse gray.
struct MaterialDesc {
    // ── base ───────────────────────────────────────────────────────────────
    Vec3 base_color{0.8F, 0.8F, 0.8F};
    float base_weight = 1.0F;
    float base_metalness = 0.0F;
    float base_diffuse_roughness = 0.0F; ///< Oren-Nayar σ for the diffuse lobe

    // ── specular (defaults per OpenPBR Surface spec) ───────────────────────
    Vec3 specular_color{1.0F, 1.0F, 1.0F};
    float specular_weight = 1.0F;
    float specular_roughness = 0.3F;
    float specular_roughness_anisotropy = 0.0F; ///< 0 = isotropic, 1 = fully anisotropic
    float specular_ior = 1.5F;

    // ── transmission ───────────────────────────────────────────────────────
    float transmission_weight = 0.0F;
    Vec3 transmission_color{1.0F, 1.0F, 1.0F};
    float transmission_depth = 0.0F; ///< Beer-law depth in centimetres; 0 = no absorption
    Vec3 transmission_scatter{0.0F, 0.0F, 0.0F};
    float transmission_scatter_anisotropy = 0.0F; ///< HG mean cosine g ∈ [-1,1]
    float transmission_dispersion_scale = 0.0F;   ///< chromatic dispersion strength; 0 = off
    float transmission_dispersion_abbe_number =
        20.0F; ///< Abbe number Vd (lower = more dispersion); OpenPBR default (20)

    // ── coat (defaults per OpenPBR Surface spec) ───────────────────────────
    float coat_weight = 0.0F;
    Vec3 coat_color{1.0F, 1.0F, 1.0F};
    float coat_roughness = 0.0F; ///< OpenPBR v1.1.2 default (0.0)
    float coat_roughness_anisotropy = 0.0F;
    float coat_ior = 1.6F;       ///< OpenPBR v1.1.2 §coat default (1.6)
    float coat_darkening = 1.0F; ///< energy darkening at base/coat interface

    // ── fuzz / sheen ───────────────────────────────────────────────────────
    float fuzz_weight = 0.0F;
    Vec3 fuzz_color{1.0F, 1.0F, 1.0F};
    float fuzz_roughness = 0.5F;

    // ── thin film ──────────────────────────────────────────────────────────
    float thin_film_weight = 0.0F;
    float thin_film_thickness = 0.5F; ///< micrometres; OpenPBR default 0.5 um
    float thin_film_ior = 1.4F;       ///< OpenPBR v1.1.2 §thin_film default (1.4)

    // ── emission ───────────────────────────────────────────────────────────
    /// Every emitter is a light source, as OpenPBR defines it; how a renderer samples it (next-event
    /// estimation, a light synthesized from the mesh, BSDF hits) is the renderer's decision and is
    /// not a material parameter.
    Vec3 emission_color{1.0F, 1.0F, 1.0F};
    float emission_luminance = 0.0F;

    // ── subsurface (OpenPBR Surface 1.1.2 names & types) ───────────────────
    float subsurface_weight = 0.0F;
    Vec3 subsurface_color{0.8F, 0.8F, 0.8F};
    float subsurface_radius = 1.0F;                  ///< scalar mean free path in centimetres; OpenPBR default 1 cm
    Vec3 subsurface_radius_scale{1.0F, 0.5F, 0.25F}; ///< per-channel RGB MFP multiplier (OpenPBR color3)
    float subsurface_scatter_anisotropy = 0.0F;      ///< HG mean cosine g ∈ [-1,1]

    // ── geometry (OpenPBR Surface 1.1.2 names) ─────────────────────────────
    float geometry_opacity = 1.0F;
    bool geometry_thin_walled = false; ///< double-sided infinitesimally-thin shell
    /// The vector3 inputs, in world space: shading normal and anisotropy tangent of the base and of
    /// the coat. OpenPBR's default is the unperturbed normal / tangent of the geometry, which is the
    /// zero vector here. A texture bound to the input (the map_geometry_* slots) replaces the value.
    Vec3 geometry_normal{0.0F, 0.0F, 0.0F};
    Vec3 geometry_tangent{0.0F, 0.0F, 0.0F};
    Vec3 geometry_coat_normal{0.0F, 0.0F, 0.0F};
    Vec3 geometry_coat_tangent{0.0F, 0.0F, 0.0F};

    // ── material model tag ─────────────────────────────────────────────────
    /// Material model this description follows. Only "openpbr" exists today;
    /// the tag is recorded so future material models can coexist in one file.
    std::string model{"openpbr"};

    // ── library metadata (pure context, not an OpenPBR input) ──────────────
    /// One-line agent-readable description from the material table's `description`
    /// key (default empty). Renderers never read it; it never changes shading.
    std::string description;
    /// Free-form labels from the material table's `tags` key, an array of strings
    /// (default empty). Agent-legible metadata like `description`: renderers never
    /// read it; it never changes shading.
    std::vector<std::string> tags;

    // ── input color space of the color values and color textures ───────────
    /// Applies to all color-valued fields above and all color texture maps
    /// below — a single material never mixes color spaces.
    MaterialColorSpace inputColorSpace = MaterialColorSpace::LinRec709;

    // ── texture maps (path + source color space + sampling metadata) ───────
    // A texture attaches to an OpenPBR input: the key is `map_` followed by the input's OpenPBR
    // name, and a bound texture replaces the input's value, as a connected image does in MaterialX.
    // Every OpenPBR input takes a map except the boolean geometry_thin_walled. The one key that
    // is not an input's name is map_orm, a packed texture that stands for two inputs at once:
    // specular_roughness in G and base_metalness in B. The first eighteen slots below are the
    // historical bindless slots of the consumer; the remaining twenty-three follow, in the order
    // of the specification. A colour map defaults to the sRGB Rec.709 encoding unless the input
    // is data (subsurface_radius_scale is a color3 of mean-free-path multipliers, never
    // color-converted); every other map is data. Each map carries its sampling metadata
    // (TextureRef): `_uv_scale`, `_uv_rotation`, `_uv_translation`, `_wrap_u`, `_wrap_v`, `_filter`
    // and `_projection` keys, see MaterialKwTables.hpp.
    TextureRef map_base_color{"", TextureColorSpace::SrgbRec709Scene};
    TextureRef map_geometry_normal{"", TextureColorSpace::Data};    ///< geometry_normal
    TextureRef map_orm{"", TextureColorSpace::Data};                ///< specular_roughness (G) and base_metalness (B)
    TextureRef map_specular_roughness{"", TextureColorSpace::Data}; ///< specular_roughness
    TextureRef map_base_metalness{"", TextureColorSpace::Data};     ///< base_metalness
    TextureRef map_emission_color{"", TextureColorSpace::SrgbRec709Scene};
    TextureRef map_geometry_coat_normal{"", TextureColorSpace::Data};  ///< geometry_coat_normal
    TextureRef map_geometry_tangent{"", TextureColorSpace::Data};      ///< geometry_tangent
    TextureRef map_geometry_coat_tangent{"", TextureColorSpace::Data}; ///< geometry_coat_tangent
    /// Textured opacity: OpenPBR's presence weight `geometry_opacity` driven by an
    /// image, so the effective α is `geometry_opacity * map_geometry_opacity.a`. A data-space
    /// texture — it carries no colour primaries. There is no separate alpha-test
    /// threshold: α *is* the coverage, resolved stochastically by the renderers.
    TextureRef map_geometry_opacity{"", TextureColorSpace::Data};
    TextureRef map_coat_weight{"", TextureColorSpace::Data};
    TextureRef map_transmission_weight{"", TextureColorSpace::Data};
    TextureRef map_subsurface_color{"", TextureColorSpace::SrgbRec709Scene};
    TextureRef map_subsurface_weight{"", TextureColorSpace::Data};
    TextureRef map_transmission_color{"", TextureColorSpace::SrgbRec709Scene};
    TextureRef map_transmission_scatter{"", TextureColorSpace::Data};
    TextureRef map_emission_luminance{"", TextureColorSpace::Data};
    TextureRef map_fuzz_weight{"", TextureColorSpace::Data};
    TextureRef map_base_weight{"", TextureColorSpace::Data};
    TextureRef map_base_diffuse_roughness{"", TextureColorSpace::Data};
    TextureRef map_specular_weight{"", TextureColorSpace::Data};
    TextureRef map_specular_color{"", TextureColorSpace::SrgbRec709Scene};
    TextureRef map_specular_roughness_anisotropy{"", TextureColorSpace::Data};
    TextureRef map_specular_ior{"", TextureColorSpace::Data};
    /// A length map stores the texel in the input's OpenPBR unit, like the scalar:
    /// centimetres for transmission_depth and subsurface_radius, micrometres for thin_film_thickness.
    TextureRef map_transmission_depth{"", TextureColorSpace::Data};
    TextureRef map_transmission_scatter_anisotropy{"", TextureColorSpace::Data};
    TextureRef map_transmission_dispersion_scale{"", TextureColorSpace::Data};
    TextureRef map_transmission_dispersion_abbe_number{"", TextureColorSpace::Data};
    TextureRef map_subsurface_radius{"", TextureColorSpace::Data};
    TextureRef map_subsurface_radius_scale{"", TextureColorSpace::Data}; ///< a color3 of data, see above
    TextureRef map_subsurface_scatter_anisotropy{"", TextureColorSpace::Data};
    TextureRef map_coat_color{"", TextureColorSpace::SrgbRec709Scene};
    TextureRef map_coat_roughness{"", TextureColorSpace::Data};
    TextureRef map_coat_roughness_anisotropy{"", TextureColorSpace::Data};
    TextureRef map_coat_ior{"", TextureColorSpace::Data};
    TextureRef map_coat_darkening{"", TextureColorSpace::Data};
    TextureRef map_fuzz_color{"", TextureColorSpace::SrgbRec709Scene};
    TextureRef map_fuzz_roughness{"", TextureColorSpace::Data};
    TextureRef map_thin_film_weight{"", TextureColorSpace::Data};
    TextureRef map_thin_film_thickness{"", TextureColorSpace::Data};
    TextureRef map_thin_film_ior{"", TextureColorSpace::Data};
};

} // namespace aether
#endif // AETHER_TYPES_MATERIALDESC_HPP
