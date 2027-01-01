#ifndef AETHER_FORMAT_MATERIALKWTABLES_HPP
#define AETHER_FORMAT_MATERIALKWTABLES_HPP

#include <algorithm>
#include <array>
#include <cstddef>
#include <optional>
#include <slang-math/slang-math.hpp>
#include <string_view>
#include <toml++/toml.hpp>

#include "aether/format/toml_readers.hpp"
#include "aether/types/MaterialDesc.hpp"

namespace aether::format {

// ── TOML value readers ─────────────────────────────────────────────────────

/// Read a TOML node as float (double → float narrowing), or nullopt.
[[nodiscard]] inline std::optional<float> asFloat(const toml::node& n) {
    if (const auto v = n.value<double>()) {
        return static_cast<float>(*v);
    }
    return std::nullopt;
}

// ── applyKw dispatch types ────────────────────────────────────────────────

/// The texture-slot struct field that holds a texture map reference.
using TextureSlot = TextureRef MaterialDesc::*;
using ScalarSetter = void (*)(MaterialDesc&, float);
using ColorSetter = void (*)(MaterialDesc&, const Vec3&);
using VectorSetter = void (*)(MaterialDesc&, const Vec3&);
using BoolSetter = void (*)(MaterialDesc&, const toml::node&);

/// Texture-slot target of a `map_X_colorspace` key: the slot whose colorSpace
/// is set, plus the warning label (the slot's `map_X` key, without the
/// `_colorspace` suffix).
struct ColorSpaceSetter {
    TextureSlot slot{};
    std::string_view label{};
};

// A constexpr, allocation-free keyword table with the small part of the
// std::unordered_map surface these tables and their invariant test consume:
// size(), find(key), begin()/end(), and pair-shaped entries (first/second).
// Inline constexpr keeps initialization non-throwing by construction; the old
// inline const unordered_maps were flagged by bugprone-throwing-static-init.
template <typename T> struct KwEntry {
    std::string_view first;
    T second;
};

template <typename T, std::size_t N> struct KwTable {
    struct Iterator {
        const KwEntry<T>* entry;

        [[nodiscard]] constexpr const KwEntry<T>& operator*() const noexcept { return *entry; }
        [[nodiscard]] constexpr const KwEntry<T>* operator->() const noexcept { return entry; }
        constexpr Iterator& operator++() noexcept {
            ++entry;
            return *this;
        }
        friend constexpr bool operator==(const Iterator&, const Iterator&) noexcept = default;
    };

    KwEntry<T> entries[N];

    [[nodiscard]] constexpr std::size_t size() const noexcept { return N; }
    [[nodiscard]] constexpr Iterator begin() const noexcept { return {entries}; }
    [[nodiscard]] constexpr Iterator end() const noexcept { return {entries + N}; }
    [[nodiscard]] constexpr Iterator find(std::string_view key) const noexcept {
        for (const KwEntry<T>& entry : entries) {
            if (entry.first == key) {
                return {&entry};
            }
        }
        return end();
    }
};

// ── Keyword dispatch tables (consumed by MaterialLibrary.cpp applyKw) ─────
// File scope: hoisted from applyKw's function-local statics so the pairing
// invariant between the texture-path and colorspace tables can be enforced
// structurally by the MaterialLibrary.KwTablePairingInvariant test (which
// includes this header directly). Internal to the material-library parser —
// not public API.

/// Texture map paths (string values): `map_X` → the texture-slot field. Keys
/// A texture attaches to an OpenPBR input: the key is `map_` followed by the
/// **verbatim OpenPBR input name** (`map_base_color`, `map_geometry_normal`,
/// ...). Every input of OpenPBR Surface 1.1.2 takes a map except the boolean
/// `geometry_thin_walled`. The one key that is not an input's name is
/// `map_orm`, the packed texture for `specular_roughness` (G) and
/// `base_metalness` (B). A bound texture replaces the input's value. Foreign-format names
/// (UsdPreviewSurface / MaterialX /
/// Wavefront MTL) are intentionally NOT accepted — files are authored in
/// OpenPBR. The first eighteen entries are the consumer's original bindless
/// slots, in their slot order; the remaining entries follow in the order of
/// the specification's parameter reference, which continues the slot range.
inline constexpr KwTable<TextureSlot, 41> texturePathSetters{{
    {"map_base_color", &MaterialDesc::map_base_color},
    {"map_geometry_normal", &MaterialDesc::map_geometry_normal},
    {"map_orm", &MaterialDesc::map_orm},
    {"map_specular_roughness", &MaterialDesc::map_specular_roughness},
    {"map_base_metalness", &MaterialDesc::map_base_metalness},
    {"map_emission_color", &MaterialDesc::map_emission_color},
    {"map_geometry_coat_normal", &MaterialDesc::map_geometry_coat_normal},
    {"map_geometry_tangent", &MaterialDesc::map_geometry_tangent},
    {"map_geometry_coat_tangent", &MaterialDesc::map_geometry_coat_tangent},
    {"map_geometry_opacity", &MaterialDesc::map_geometry_opacity},
    {"map_coat_weight", &MaterialDesc::map_coat_weight},
    {"map_transmission_weight", &MaterialDesc::map_transmission_weight},
    {"map_subsurface_color", &MaterialDesc::map_subsurface_color},
    {"map_subsurface_weight", &MaterialDesc::map_subsurface_weight},
    {"map_transmission_color", &MaterialDesc::map_transmission_color},
    {"map_transmission_scatter", &MaterialDesc::map_transmission_scatter},
    {"map_emission_luminance", &MaterialDesc::map_emission_luminance},
    {"map_fuzz_weight", &MaterialDesc::map_fuzz_weight},
    {"map_base_weight", &MaterialDesc::map_base_weight},
    {"map_base_diffuse_roughness", &MaterialDesc::map_base_diffuse_roughness},
    {"map_specular_weight", &MaterialDesc::map_specular_weight},
    {"map_specular_color", &MaterialDesc::map_specular_color},
    {"map_specular_roughness_anisotropy", &MaterialDesc::map_specular_roughness_anisotropy},
    {"map_specular_ior", &MaterialDesc::map_specular_ior},
    {"map_transmission_depth", &MaterialDesc::map_transmission_depth},
    {"map_transmission_scatter_anisotropy", &MaterialDesc::map_transmission_scatter_anisotropy},
    {"map_transmission_dispersion_scale", &MaterialDesc::map_transmission_dispersion_scale},
    {"map_transmission_dispersion_abbe_number", &MaterialDesc::map_transmission_dispersion_abbe_number},
    {"map_subsurface_radius", &MaterialDesc::map_subsurface_radius},
    {"map_subsurface_radius_scale", &MaterialDesc::map_subsurface_radius_scale},
    {"map_subsurface_scatter_anisotropy", &MaterialDesc::map_subsurface_scatter_anisotropy},
    {"map_coat_color", &MaterialDesc::map_coat_color},
    {"map_coat_roughness", &MaterialDesc::map_coat_roughness},
    {"map_coat_roughness_anisotropy", &MaterialDesc::map_coat_roughness_anisotropy},
    {"map_coat_ior", &MaterialDesc::map_coat_ior},
    {"map_coat_darkening", &MaterialDesc::map_coat_darkening},
    {"map_fuzz_color", &MaterialDesc::map_fuzz_color},
    {"map_fuzz_roughness", &MaterialDesc::map_fuzz_roughness},
    {"map_thin_film_weight", &MaterialDesc::map_thin_film_weight},
    {"map_thin_film_thickness", &MaterialDesc::map_thin_film_thickness},
    {"map_thin_film_ior", &MaterialDesc::map_thin_film_ior},
}};

/// Texture map color spaces (ColorInterop interop IDs): `map_X_colorspace` →
/// the same slot + its warning label. Unknown tokens keep the slot's default
/// and warn (in applyKw) — silently treating a wrong color space as data
/// would render wrong colors.
inline constexpr KwTable<ColorSpaceSetter, 41> colorspaceSetters{{
    {"map_base_color_colorspace", {&MaterialDesc::map_base_color, "map_base_color"}},
    {"map_geometry_normal_colorspace", {&MaterialDesc::map_geometry_normal, "map_geometry_normal"}},
    {"map_orm_colorspace", {&MaterialDesc::map_orm, "map_orm"}},
    {"map_specular_roughness_colorspace", {&MaterialDesc::map_specular_roughness, "map_specular_roughness"}},
    {"map_base_metalness_colorspace", {&MaterialDesc::map_base_metalness, "map_base_metalness"}},
    {"map_emission_color_colorspace", {&MaterialDesc::map_emission_color, "map_emission_color"}},
    {"map_geometry_coat_normal_colorspace", {&MaterialDesc::map_geometry_coat_normal, "map_geometry_coat_normal"}},
    {"map_geometry_tangent_colorspace", {&MaterialDesc::map_geometry_tangent, "map_geometry_tangent"}},
    {"map_geometry_coat_tangent_colorspace", {&MaterialDesc::map_geometry_coat_tangent, "map_geometry_coat_tangent"}},
    {"map_geometry_opacity_colorspace", {&MaterialDesc::map_geometry_opacity, "map_geometry_opacity"}},
    {"map_coat_weight_colorspace", {&MaterialDesc::map_coat_weight, "map_coat_weight"}},
    {"map_transmission_weight_colorspace", {&MaterialDesc::map_transmission_weight, "map_transmission_weight"}},
    {"map_subsurface_color_colorspace", {&MaterialDesc::map_subsurface_color, "map_subsurface_color"}},
    {"map_subsurface_weight_colorspace", {&MaterialDesc::map_subsurface_weight, "map_subsurface_weight"}},
    {"map_transmission_color_colorspace", {&MaterialDesc::map_transmission_color, "map_transmission_color"}},
    {"map_transmission_scatter_colorspace", {&MaterialDesc::map_transmission_scatter, "map_transmission_scatter"}},
    {"map_emission_luminance_colorspace", {&MaterialDesc::map_emission_luminance, "map_emission_luminance"}},
    {"map_fuzz_weight_colorspace", {&MaterialDesc::map_fuzz_weight, "map_fuzz_weight"}},
    {"map_base_weight_colorspace", {&MaterialDesc::map_base_weight, "map_base_weight"}},
    {"map_base_diffuse_roughness_colorspace",
     {&MaterialDesc::map_base_diffuse_roughness, "map_base_diffuse_roughness"}},
    {"map_specular_weight_colorspace", {&MaterialDesc::map_specular_weight, "map_specular_weight"}},
    {"map_specular_color_colorspace", {&MaterialDesc::map_specular_color, "map_specular_color"}},
    {"map_specular_roughness_anisotropy_colorspace",
     {&MaterialDesc::map_specular_roughness_anisotropy, "map_specular_roughness_anisotropy"}},
    {"map_specular_ior_colorspace", {&MaterialDesc::map_specular_ior, "map_specular_ior"}},
    {"map_transmission_depth_colorspace", {&MaterialDesc::map_transmission_depth, "map_transmission_depth"}},
    {"map_transmission_scatter_anisotropy_colorspace",
     {&MaterialDesc::map_transmission_scatter_anisotropy, "map_transmission_scatter_anisotropy"}},
    {"map_transmission_dispersion_scale_colorspace",
     {&MaterialDesc::map_transmission_dispersion_scale, "map_transmission_dispersion_scale"}},
    {"map_transmission_dispersion_abbe_number_colorspace",
     {&MaterialDesc::map_transmission_dispersion_abbe_number, "map_transmission_dispersion_abbe_number"}},
    {"map_subsurface_radius_colorspace", {&MaterialDesc::map_subsurface_radius, "map_subsurface_radius"}},
    {"map_subsurface_radius_scale_colorspace",
     {&MaterialDesc::map_subsurface_radius_scale, "map_subsurface_radius_scale"}},
    {"map_subsurface_scatter_anisotropy_colorspace",
     {&MaterialDesc::map_subsurface_scatter_anisotropy, "map_subsurface_scatter_anisotropy"}},
    {"map_coat_color_colorspace", {&MaterialDesc::map_coat_color, "map_coat_color"}},
    {"map_coat_roughness_colorspace", {&MaterialDesc::map_coat_roughness, "map_coat_roughness"}},
    {"map_coat_roughness_anisotropy_colorspace",
     {&MaterialDesc::map_coat_roughness_anisotropy, "map_coat_roughness_anisotropy"}},
    {"map_coat_ior_colorspace", {&MaterialDesc::map_coat_ior, "map_coat_ior"}},
    {"map_coat_darkening_colorspace", {&MaterialDesc::map_coat_darkening, "map_coat_darkening"}},
    {"map_fuzz_color_colorspace", {&MaterialDesc::map_fuzz_color, "map_fuzz_color"}},
    {"map_fuzz_roughness_colorspace", {&MaterialDesc::map_fuzz_roughness, "map_fuzz_roughness"}},
    {"map_thin_film_weight_colorspace", {&MaterialDesc::map_thin_film_weight, "map_thin_film_weight"}},
    {"map_thin_film_thickness_colorspace", {&MaterialDesc::map_thin_film_thickness, "map_thin_film_thickness"}},
    {"map_thin_film_ior_colorspace", {&MaterialDesc::map_thin_film_ior, "map_thin_film_ior"}},
}};

/// One kind of per-map texture metadata (TextureRef). A key is a texture-path key plus the
/// kind's suffix: `map_base_color_uv_scale`. The kinds pair with the texture-path table the way
/// the colorspace table does, by construction: a suffix behind a key that is not in
/// `texturePathSetters` is not a key of the format (applyKw reports it as unknown).
struct TextureMetadataKind {
    std::string_view suffix; ///< appended to a `map_X` key, with the leading underscore
    std::string_view label;  ///< the kind's name in messages, e.g. "uv_scale"
    /// Applies `value` to `ref`. Sets `applied` to false when the value is not of the kind's
    /// type (two numbers, a number, or a known token) and leaves the default in place.
    void (*set)(TextureRef& ref, const toml::node& value, bool& applied) = nullptr;
};

/// The seven kinds of per-map texture metadata: the UV transform, the wrap modes, the filter
/// and the projection (Aether README, Texture metadata). Their defaults are the identity
/// lookup, the ones of a default-constructed TextureRef.
inline constexpr std::array<TextureMetadataKind, 7> textureMetadataKinds{{
    {"_uv_scale",
     "uv_scale",
     [](TextureRef& ref, const toml::node& value, bool& applied) {
         if (const auto v = asVec2(value)) {
             ref.uvScale = *v;
         } else {
             applied = false;
         }
     }},
    {"_uv_rotation",
     "uv_rotation",
     [](TextureRef& ref, const toml::node& value, bool& applied) {
         if (const auto f = asFloat(value)) {
             ref.uvRotation = *f;
         } else {
             applied = false;
         }
     }},
    {"_uv_translation",
     "uv_translation",
     [](TextureRef& ref, const toml::node& value, bool& applied) {
         if (const auto v = asVec2(value)) {
             ref.uvTranslation = *v;
         } else {
             applied = false;
         }
     }},
    {"_wrap_u",
     "wrap_u",
     [](TextureRef& ref, const toml::node& value, bool& applied) {
         if (const auto w = parseTextureWrap(value.value_or<std::string>(""))) {
             ref.wrapU = *w;
         } else {
             applied = false;
         }
     }},
    {"_wrap_v",
     "wrap_v",
     [](TextureRef& ref, const toml::node& value, bool& applied) {
         if (const auto w = parseTextureWrap(value.value_or<std::string>(""))) {
             ref.wrapV = *w;
         } else {
             applied = false;
         }
     }},
    {"_filter",
     "filter",
     [](TextureRef& ref, const toml::node& value, bool& applied) {
         if (const auto f = parseTextureFilter(value.value_or<std::string>(""))) {
             ref.filter = *f;
         } else {
             applied = false;
         }
     }},
    {"_projection",
     "projection",
     [](TextureRef& ref, const toml::node& value, bool& applied) {
         if (const auto p = parseTextureProjection(value.value_or<std::string>(""))) {
             ref.projection = *p;
         } else {
             applied = false;
         }
     }},
}};

/// Colour keywords (3-element arrays). Aether records colors verbatim in the
/// declared input color space (MaterialDesc::inputColorSpace); the consumer
/// performs any conversion. Non-color data (subsurface_radius_scale,
/// transmission_scatter) is never color-converted.
inline constexpr KwTable<ColorSetter, 9> colorSetters{{
    {"base_color", [](MaterialDesc& d, const Vec3& v) { d.base_color = v; }},
    {"specular_color", [](MaterialDesc& d, const Vec3& v) { d.specular_color = v; }},
    {"transmission_color", [](MaterialDesc& d, const Vec3& v) { d.transmission_color = v; }},
    {"transmission_scatter", [](MaterialDesc& d, const Vec3& v) { d.transmission_scatter = v; }},
    {"coat_color", [](MaterialDesc& d, const Vec3& v) { d.coat_color = v; }},
    {"fuzz_color", [](MaterialDesc& d, const Vec3& v) { d.fuzz_color = v; }},
    {"emission_color", [](MaterialDesc& d, const Vec3& v) { d.emission_color = v; }},
    {"subsurface_color", [](MaterialDesc& d, const Vec3& v) { d.subsurface_color = v; }},
    {"subsurface_radius_scale", [](MaterialDesc& d, const Vec3& v) { d.subsurface_radius_scale = v; }},
}};

/// Vector keywords (3-element arrays): the OpenPBR vector3 inputs. The zero vector is OpenPBR's
/// default, the unperturbed normal / tangent of the geometry.
inline constexpr KwTable<VectorSetter, 4> vectorSetters{{
    {"geometry_normal", [](MaterialDesc& d, const Vec3& v) { d.geometry_normal = v; }},
    {"geometry_tangent", [](MaterialDesc& d, const Vec3& v) { d.geometry_tangent = v; }},
    {"geometry_coat_normal", [](MaterialDesc& d, const Vec3& v) { d.geometry_coat_normal = v; }},
    {"geometry_coat_tangent", [](MaterialDesc& d, const Vec3& v) { d.geometry_coat_tangent = v; }},
}};

/// Boolean keyword (bool, or a numeric 0/1 — see applyKw).
inline constexpr KwTable<BoolSetter, 1> boolSetters{{
    {"geometry_thin_walled",
     [](MaterialDesc& d, const toml::node& v) {
         if (const auto b = v.value<bool>()) {
             d.geometry_thin_walled = *b;
         } else if (const auto f = asFloat(v)) {
             d.geometry_thin_walled = (*f != 0.0F);
         }
     }},
}};

/// Scalar keywords (floats; per-field clamping lives in the setters). The three lengths are stored
/// verbatim in OpenPBR's unit: subsurface_radius and transmission_depth in centimetres,
/// thin_film_thickness in micrometres.
inline constexpr KwTable<ScalarSetter, 27> scalarSetters{{
    {"base_weight", [](MaterialDesc& d, float f) { d.base_weight = sm::saturate(f); }},
    {"base_metalness", [](MaterialDesc& d, float f) { d.base_metalness = f; }},
    {"base_diffuse_roughness", [](MaterialDesc& d, float f) { d.base_diffuse_roughness = f; }},
    {"specular_weight", [](MaterialDesc& d, float f) { d.specular_weight = std::max(f, 0.0F); }},
    {"specular_roughness", [](MaterialDesc& d, float f) { d.specular_roughness = sm::saturate(f); }},
    {"specular_roughness_anisotropy",
     [](MaterialDesc& d, float f) { d.specular_roughness_anisotropy = sm::saturate(f); }},
    {"specular_ior", [](MaterialDesc& d, float f) { d.specular_ior = std::max(f, 1.0F); }},
    {"transmission_weight", [](MaterialDesc& d, float f) { d.transmission_weight = sm::saturate(f); }},
    {"transmission_depth", [](MaterialDesc& d, float f) { d.transmission_depth = f; }},
    {"transmission_scatter_anisotropy",
     [](MaterialDesc& d, float f) { d.transmission_scatter_anisotropy = std::clamp(f, -1.0F, 1.0F); }},
    {"transmission_dispersion_scale",
     [](MaterialDesc& d, float f) { d.transmission_dispersion_scale = std::max(f, 0.0F); }},
    {"transmission_dispersion_abbe_number",
     [](MaterialDesc& d, float f) { d.transmission_dispersion_abbe_number = f; }},
    {"thin_film_weight", [](MaterialDesc& d, float f) { d.thin_film_weight = sm::saturate(f); }},
    {"thin_film_thickness", [](MaterialDesc& d, float f) { d.thin_film_thickness = std::max(f, 0.0F); }},
    {"thin_film_ior", [](MaterialDesc& d, float f) { d.thin_film_ior = std::max(f, 1.0F); }},
    {"coat_weight", [](MaterialDesc& d, float f) { d.coat_weight = sm::saturate(f); }},
    {"coat_roughness", [](MaterialDesc& d, float f) { d.coat_roughness = sm::saturate(f); }},
    {"coat_roughness_anisotropy", [](MaterialDesc& d, float f) { d.coat_roughness_anisotropy = sm::saturate(f); }},
    {"coat_ior", [](MaterialDesc& d, float f) { d.coat_ior = std::max(f, 1.0F); }},
    {"coat_darkening", [](MaterialDesc& d, float f) { d.coat_darkening = f; }},
    {"fuzz_weight", [](MaterialDesc& d, float f) { d.fuzz_weight = sm::saturate(f); }},
    {"fuzz_roughness", [](MaterialDesc& d, float f) { d.fuzz_roughness = f; }},
    {"emission_luminance", [](MaterialDesc& d, float f) { d.emission_luminance = f; }},
    {"subsurface_weight", [](MaterialDesc& d, float f) { d.subsurface_weight = sm::saturate(f); }},
    {"subsurface_radius", [](MaterialDesc& d, float f) { d.subsurface_radius = f; }},
    {"subsurface_scatter_anisotropy",
     [](MaterialDesc& d, float f) { d.subsurface_scatter_anisotropy = std::clamp(f, -1.0F, 1.0F); }},
    {"geometry_opacity", [](MaterialDesc& d, float f) { d.geometry_opacity = sm::saturate(f); }},
}};

} // namespace aether::format
#endif // AETHER_FORMAT_MATERIALKWTABLES_HPP
