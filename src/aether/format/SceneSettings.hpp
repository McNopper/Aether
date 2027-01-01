#ifndef AETHER_FORMAT_SCENESETTINGS_HPP
#define AETHER_FORMAT_SCENESETTINGS_HPP

#include <filesystem>
#include <optional>
#include <string>
#include <toml++/toml.hpp>

#include "aether/types/SceneDesc.hpp"

namespace aether {

// Internal helpers shared by SceneParser.cpp and SceneSettings.cpp (the settings
// sections of a scene file). Not part of the public reader API.

/// A quaternion stored on disk as [qx, qy, qz, qw] into a slang-math (x,y,z,w) quat.
[[nodiscard]] std::optional<Quat> asQuat(const toml::node& n);

/// Euler keys rotate_x, rotate_y, rotate_z (degrees) composed as qz * qy * qx; nullopt when none present.
[[nodiscard]] std::optional<Quat> parseEulerRotation(const toml::table& tbl);

/// Shared TRS keys (translate, rotate/[Euler], scale); only keys present are written.
void parseTRS(const toml::table& tbl,
              std::optional<Vec3>& translation,
              std::optional<Quat>& rotation,
              std::optional<Vec3>& scale);

/// Apply the five optional settings sections ([render], [camera], [tonemap],
/// [post_tonemap], [haze]), each resolving an optional `reference` preset in
/// @p sceneDir first and then in @p assetsDir (skipped when empty), before the
/// inline keys of the section. A reference found in neither directory, or that
/// is not valid TOML, fails with false and a message in @p errorMessage naming
/// the reference, the section and the searched directories (never an inline-only
/// fallback). Also runs the `[haze]` and `environment_rotation` validations.
[[nodiscard]] bool applySettingsSections(const toml::table& root,
                                         const std::filesystem::path& sceneDir,
                                         const std::filesystem::path& assetsDir,
                                         SceneDesc& desc,
                                         std::string* errorMessage);

} // namespace aether

#endif // AETHER_FORMAT_SCENESETTINGS_HPP
