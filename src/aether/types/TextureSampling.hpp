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
/// of the mesh, or the object space of the instance (Aether README, Texture conventions).
enum class TextureProjection : std::uint8_t {
    UV = 0, ///< "uv"
    Box,    ///< "box"    — triplanar blend by the object-space normal
    Sphere, ///< "sphere" — direction from the object origin
    Tube,   ///< "tube"   — angle about the object axis plus height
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
