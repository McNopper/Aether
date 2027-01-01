#include "aether/format/SceneSettings.hpp"

#include <cmath>
#include <cstdint>
#include <filesystem>
#include <optional>
#include <string>
#include <string_view>
#include <toml++/toml.hpp>
#include <vector>

#include "aether/format/toml_readers.hpp"

namespace aether {

namespace {

/// Resolve a `scale` value: a single number (uniform) or a 3-element array.
[[nodiscard]] std::optional<Vec3> asScale(const toml::node& n) {
    if (const auto s = n.value<double>()) {
        const auto scale = static_cast<float>(*s);
        return Vec3{scale, scale, scale};
    }
    return asVec3(n);
}

} // namespace

/// Parse Euler rotation (rotate_x, rotate_y, rotate_z in degrees) from a TOML table.
/// Composed in XYZ order: q = qz * qy * qx. Returns nullopt if no Euler angles present.
std::optional<Quat> parseEulerRotation(const toml::table& tbl) {
    const auto rxDeg = tbl["rotate_x"].value<double>();
    const auto ryDeg = tbl["rotate_y"].value<double>();
    const auto rzDeg = tbl["rotate_z"].value<double>();
    if (!rxDeg && !ryDeg && !rzDeg) {
        return std::nullopt;
    }
    const auto qx = sm::angleAxis(sm::radians(static_cast<float>(rxDeg.value_or(0.0))), Vec3{1.0F, 0.0F, 0.0F});
    const auto qy = sm::angleAxis(sm::radians(static_cast<float>(ryDeg.value_or(0.0))), Vec3{0.0F, 1.0F, 0.0F});
    const auto qz = sm::angleAxis(sm::radians(static_cast<float>(rzDeg.value_or(0.0))), Vec3{0.0F, 0.0F, 1.0F});
    return qz * qy * qx;
}

void parseTRS(const toml::table& tbl,
              std::optional<Vec3>& translation,
              std::optional<Quat>& rotation,
              std::optional<Vec3>& scale) {
    if (const auto* t = tbl.get("translate")) {
        if (const auto p = asVec3(*t)) {
            translation = *p;
        }
    }
    if (const auto* r = tbl.get("rotate")) {
        if (const auto q = asQuat(*r)) {
            rotation = *q;
        }
    } else if (const auto euler = parseEulerRotation(tbl)) {
        rotation = *euler;
    }
    if (const auto* s = tbl.get("scale")) {
        scale = asScale(*s).value_or(Vec3{1.0F, 1.0F, 1.0F});
    }
}

namespace {

// ── Section appliers ────────────────────────────────────────────────────────
// Each applies only the keys present in @p tbl, so a referenced base file can be
// applied first and an inline table applied on top to override individual keys.

void applyCamera(const toml::table& cam, SceneDesc& desc) {
    parseTRS(cam, desc.camera.translation, desc.camera.rotation, desc.camera.scale);

    // Camera-from-node (ANI8): bound against the completed [[node]] graph in
    // parse() - the settings sections parse before the node array.
    if (const auto node = cam["node"].value<std::string>()) {
        desc.camera.nodeId = *node;
    }

    if (const auto vfov = cam["vertical_field_of_view"].value<double>()) {
        desc.camera.vfov = static_cast<float>(*vfov);
    }
    if (const auto ev = cam["ev100"].value<double>()) {
        desc.camera.ev100 = static_cast<float>(*ev);
    }
    if (const auto exposure = cam["exposure_compensation_ev"].value<double>()) {
        desc.camera.exposureCompensationEv = static_cast<float>(*exposure);
    }
    if (const auto radius = cam["lens_radius"].value<double>()) {
        desc.camera.lensRadius = static_cast<float>(*radius);
    }
    if (const auto focus = cam["focus_distance"].value<double>()) {
        desc.camera.focusDistance = static_cast<float>(*focus);
    }
}

void applyRender(const toml::table& render, SceneDesc& desc) {
    if (const auto v = render["samples_per_pixel"].value<std::int64_t>()) {
        desc.spp = static_cast<std::uint32_t>(*v);
    }
    if (const auto v = render["max_depth"].value<std::int64_t>()) {
        desc.maxDepth = static_cast<std::uint32_t>(*v);
    }
    if (const auto v = render["environment_unit_nits"].value<double>()) {
        desc.envUnitNits = static_cast<float>(*v);
    }
    if (const auto v = render["environment_map"].value<std::string>()) {
        desc.envMapFile = *v;
    }
    if (const auto* rotation = render.get("environment_rotation")) {
        // The zero sentinel makes malformed input visible to validateEnvironmentRotation().
        desc.environmentRotation = asQuat(*rotation).value_or(Quat{0.0F, 0.0F, 0.0F, 0.0F});
    }
    if (const auto v = render["working_color_space"].value<std::string>()) {
        desc.workingColorSpace = *v;
    }

    // Presentation-stage toggles, recorded as data only (interpretation is the
    // consumer's). Within one table flat keys are read first, then `stages.*`;
    // preset tables run before the inline table, so an inline flat key beats a
    // preset `stages.*` key.
    if (const auto v = render["enable_accumulation_stage"].value<bool>()) {
        desc.renderStages.accumulation = *v;
    }
    if (const auto v = render["enable_denoiser_stage"].value<bool>()) {
        desc.renderStages.denoiser = *v;
    }
    if (const auto v = render["enable_tonemapper_stage"].value<bool>()) {
        desc.renderStages.tonemapper = *v;
    }
    if (const toml::table* stages = render["stages"].as_table()) {
        if (const auto v = (*stages)["accumulation"].value<bool>()) {
            desc.renderStages.accumulation = *v;
        }
        if (const auto v = (*stages)["denoiser"].value<bool>()) {
            desc.renderStages.denoiser = *v;
        }
        if (const auto v = (*stages)["tonemapper"].value<bool>()) {
            desc.renderStages.tonemapper = *v;
        }
    }
}

void applyTonemap(const toml::table& tonemap, SceneDesc& desc) {
    if (const auto v = tonemap["tonemapper"].value<std::string>()) {
        desc.tonemapper = *v;
    }
}

void applyPostTonemap(const toml::table& postTonemap, SceneDesc& desc) {
    if (const auto v = postTonemap["renderer"].value<std::string>()) {
        desc.postTonemapRenderer = *v;
    }
}

void applyHaze(const toml::table& haze, SceneDesc& desc) {
    if (const auto v = haze["density"].value<double>()) {
        desc.hazeDensity = static_cast<float>(*v);
    }
    if (const auto v = haze["height"].value<double>()) {
        desc.hazeHeight = static_cast<float>(*v);
    }
}

/// [haze] is off unless both keys are there, with a finite density of at
/// least 0 and a finite height above 0.
bool validateHaze(const SceneDesc& desc, std::string* errorMessage) {
    if (!desc.hazeDensity.has_value() && !desc.hazeHeight.has_value()) {
        return true;
    }
    if (desc.hazeDensity.has_value() && desc.hazeHeight.has_value()) {
        const float density = *desc.hazeDensity;
        const float height = *desc.hazeHeight;
        if (std::isfinite(density) && density >= 0.0F && std::isfinite(height) && height > 0.0F) {
            return true;
        }
    }
    if (errorMessage != nullptr) {
        *errorMessage = "[haze] needs both density (per metre, at least 0) and height (metres, above 0)";
    }
    return false;
}

bool validateEnvironmentRotation(SceneDesc& desc, std::string* errorMessage) {
    if (!desc.environmentRotation) {
        return true;
    }
    const Quat q = *desc.environmentRotation;
    const float norm = std::sqrt(q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w);
    if (!std::isfinite(q.x) || !std::isfinite(q.y) || !std::isfinite(q.z) || !std::isfinite(q.w) || !(norm > 0.0F) ||
        !std::isfinite(norm)) {
        if (errorMessage != nullptr) {
            *errorMessage = "[render] environment_rotation must hold 4 finite numbers [qx, qy, qz, qw] "
                            "forming a nonzero rotation";
        }
        return false;
    }
    desc.environmentRotation = sm::normalize(q);
    return true;
}

using SectionFn = void (*)(const toml::table&, SceneDesc&);

[[nodiscard]] std::string formatDirs(const std::vector<std::filesystem::path>& dirs) {
    std::string out;
    for (const auto& dir : dirs) {
        if (!out.empty()) {
            out += ", ";
        }
        out += dir.empty() ? "." : dir.string();
    }
    return out;
}

/// Resolve a `[section]` that may carry an external `reference` (a base preset
/// file, applied first) plus inline keys that override it. References are
/// searched in the scene file's directory first and then in @p assetsDir (when
/// non-empty). Missing or malformed references fail the parse — never an
/// inline-only fallback.
bool resolveSection(const toml::table& root,
                    std::string_view key,
                    const std::filesystem::path& baseDir,
                    const std::filesystem::path& assetsDir,
                    SceneDesc& desc,
                    SectionFn apply,
                    std::string* errorMessage) {
    const toml::table* tbl = root[key].as_table();
    if (tbl == nullptr) {
        return true;
    }
    if (tbl->contains("reference")) {
        const auto ref = (*tbl)["reference"].value<std::string>();
        std::vector<std::filesystem::path> dirs{baseDir};
        if (!assetsDir.empty()) {
            dirs.push_back(assetsDir);
        }
        const std::string dirList = formatDirs(dirs);
        const std::string label = "[" + std::string(key) + "] reference";
        auto fail = [&](const std::string& detail) {
            if (errorMessage != nullptr) {
                *errorMessage = label + " " + detail + " (searched directories: " + dirList + ")";
            }
            return false;
        };
        if (!ref || ref->empty()) {
            return fail("must be a non-empty path string");
        }
        std::filesystem::path resolved;
        std::error_code ec;
        for (const auto& dir : dirs) {
            const std::filesystem::path candidate = dir / *ref;
            if (std::filesystem::is_regular_file(candidate, ec)) {
                resolved = candidate.lexically_normal();
                break;
            }
        }
        if (resolved.empty()) {
            return fail("'" + *ref + "' was not found");
        }
        try {
            const toml::table ext = toml::parse_file(resolved.string());
            apply(ext, desc);
        } catch (const toml::parse_error& e) {
            return fail("'" + *ref + "' at '" + resolved.string() +
                        "' is not valid TOML: " + std::string(e.description()));
        }
    }
    apply(*tbl, desc);
    return true;
}

} // namespace

bool applySettingsSections(const toml::table& root,
                           const std::filesystem::path& sceneDir,
                           const std::filesystem::path& assetsDir,
                           SceneDesc& desc,
                           std::string* errorMessage) {
    if (!resolveSection(root, "render", sceneDir, assetsDir, desc, applyRender, errorMessage) ||
        !resolveSection(root, "camera", sceneDir, assetsDir, desc, applyCamera, errorMessage) ||
        !resolveSection(root, "tonemap", sceneDir, assetsDir, desc, applyTonemap, errorMessage) ||
        !resolveSection(root, "post_tonemap", sceneDir, assetsDir, desc, applyPostTonemap, errorMessage) ||
        !resolveSection(root, "haze", sceneDir, assetsDir, desc, applyHaze, errorMessage)) {
        return false;
    }
    return validateHaze(desc, errorMessage) && validateEnvironmentRotation(desc, errorMessage);
}

} // namespace aether
