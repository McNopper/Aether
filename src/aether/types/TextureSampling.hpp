#ifndef AETHER_TYPES_TEXTURESAMPLING_HPP
#define AETHER_TYPES_TEXTURESAMPLING_HPP

#include <cstdint>
#include <optional>
#include <string_view>

namespace aether {

/// How a map's texture coordinates continue outside [0, 1] (`<map>_wrap_u`, `<map>_wrap_v`).
/// Format-level texture metadata like `TextureColorSpace`: never an OpenPBR input.
enum class TextureWrap : std::uint8_t {
    Repeat = 0, ///< "repeat" — the map tiles
    Clamp,      ///< "clamp"  — the edge texels are extended
    Border,     ///< "border" — transparent black outside [0, 1]
    Mirror,     ///< "mirror" — the map tiles, mirrored at every integer
};

/// Texel interpolation of a map (`<map>_filter`).
enum class TextureFilter : std::uint8_t {
    Linear = 0, ///< "linear" — bilinear, mip-mapped, anisotropic
    Nearest,    ///< "nearest" — one texel, no interpolation
};

/// Where the texture coordinates of a map come from (`<map>_projection`): the texture coordinates
/// of the mesh, or the object space of the instance through one of Blender's Image Texture node
/// projections (Aether README, Texture metadata).
enum class TextureProjection : std::uint8_t {
    UV = 0, ///< "uv"     — the mesh texture coordinates
    Box,    ///< "box"    — one of the three axis planes, by the object-space normal (projection_blend 0)
    Sphere, ///< "sphere" — the direction from the object-space point (0.5, 0.5, -0.5)
    Tube,   ///< "tube"   — the direction about the axis through that point, plus the height
};

/// Parse a wrap token. Returns nullopt for unknown tokens — callers decide how to report it.
[[nodiscard]] constexpr std::optional<TextureWrap> parseTextureWrap(std::string_view token) noexcept {
    if (token == "repeat") {
        return TextureWrap::Repeat;
    }
    if (token == "clamp") {
        return TextureWrap::Clamp;
    }
    if (token == "border") {
        return TextureWrap::Border;
    }
    if (token == "mirror") {
        return TextureWrap::Mirror;
    }
    return std::nullopt;
}

/// Parse a filter token. Returns nullopt for unknown tokens.
[[nodiscard]] constexpr std::optional<TextureFilter> parseTextureFilter(std::string_view token) noexcept {
    if (token == "linear") {
        return TextureFilter::Linear;
    }
    if (token == "nearest") {
        return TextureFilter::Nearest;
    }
    return std::nullopt;
}

/// Parse a projection token. Returns nullopt for unknown tokens.
[[nodiscard]] constexpr std::optional<TextureProjection> parseTextureProjection(std::string_view token) noexcept {
    if (token == "uv") {
        return TextureProjection::UV;
    }
    if (token == "box") {
        return TextureProjection::Box;
    }
    if (token == "sphere") {
        return TextureProjection::Sphere;
    }
    if (token == "tube") {
        return TextureProjection::Tube;
    }
    return std::nullopt;
}

} // namespace aether
#endif // AETHER_TYPES_TEXTURESAMPLING_HPP
