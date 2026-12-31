#include "aether/format/MaterialLibrary.hpp"

#include <iostream>
#include <optional>
#include <string>
#include <string_view>
#include <toml++/toml.hpp>
#include <vector>

#include "aether/format/MaterialKwTables.hpp"
#include "aether/format/toml_readers.hpp"

namespace aether {
namespace {

// ── Parameter dispatch ────────────────────────────────────────────────────

/// A TOML value as a message quotes it: a string in quotes, anything else by its kind.
[[nodiscard]] std::string describeValue(const toml::node& value) {
    if (const auto s = value.value<std::string>()) {
        return "\"" + *s + "\"";
    }
    if (value.is_array()) {
        return "(an array)";
    }
    if (value.is_table()) {
        return "(a table)";
    }
    if (value.is_boolean()) {
        return "(a Boolean)";
    }
    if (value.is_number()) {
        return "(a number)";
    }
    return "(a value)";
}

/// Apply one key of a material table. Returns false when the key is not an
/// OpenPBR Surface 1.1.2 input, one of its maps, a map's color space or a map's
/// sampling metadata; the caller reports it, so a renderer-specific or
/// misspelled key never passes silently. Foreign-format names (UsdPreviewSurface /
/// MaterialX / Wavefront MTL) are intentionally NOT accepted - files are
/// authored in OpenPBR.
[[nodiscard]] bool applyKw(MaterialDesc& p, std::string_view kw, const toml::node& value) {
    // Dispatch tables live in MaterialKwTables.hpp (file scope, shared with
    // the KwTablePairingInvariant test); the order below is the parser's
    // contract: texture paths, color spaces, colors, vectors, bools, scalars.
    //
    // ── Texture map paths (string values) ────────────────────────────────
    if (const auto it = format::texturePathSetters.find(kw); it != format::texturePathSetters.end()) {
        (p.*(it->second)).path = value.value_or<std::string>("");
        return true;
    }

    // ── Texture map color spaces (ColorInterop interop IDs) ──────────────
    // Unknown tokens keep the slot's default and warn - silently treating a
    // wrong color space as data would render wrong colors.
    if (const auto it = format::colorspaceSetters.find(kw); it != format::colorspaceSetters.end()) {
        const std::string token = value.value_or<std::string>("");
        if (const auto cs = parseTextureColorSpace(token)) {
            (p.*(it->second.slot)).colorSpace = *cs;
        } else {
            std::cerr << "[aether] unsupported texture colorspace \"" << token << "\" for " << it->second.label << "\n";
        }
        return true;
    }

    // ── Color keywords (3-element arrays) ────────────────────────────────
    if (const auto it = format::colorSetters.find(kw); it != format::colorSetters.end()) {
        if (const auto c = asVec3(value)) {
            it->second(p, *c);
        }
        return true;
    }

    // ── Vector keywords (3-element arrays): the OpenPBR vector3 inputs ────
    if (const auto it = format::vectorSetters.find(kw); it != format::vectorSetters.end()) {
        if (const auto c = asVec3(value)) {
            it->second(p, *c);
        }
        return true;
    }

    // ── Boolean keyword ──────────────────────────────────────────────────
    if (const auto it = format::boolSetters.find(kw); it != format::boolSetters.end()) {
        it->second(p, value);
        return true;
    }

    // ── Per-map texture metadata: the UV transform, wrap modes, filter and projection ──
    // A key is a texture-path key plus a kind's suffix (`map_base_color_uv_scale`), for every
    // key of the texture-path table. A suffix behind a key that is not in that table is not a
    // key of the format and is reported below as unknown. A value that is not of the kind's
    // type — two numbers, a number, or a known token — keeps the slot's default and is reported,
    // like an unknown color space token.
    for (const format::TextureMetadataKind& kind : format::textureMetadataKinds) {
        if (!kw.ends_with(kind.suffix)) {
            continue;
        }
        const auto it = format::texturePathSetters.find(kw.substr(0, kw.size() - kind.suffix.size()));
        if (it == format::texturePathSetters.end()) {
            break;
        }
        bool applied = true;
        kind.set(p.*(it->second), value, applied);
        if (!applied) {
            std::cerr << "[aether] unsupported " << kind.label << " " << describeValue(value) << " for " << it->first
                      << ", keeping the default\n";
        }
        return true;
    }

    // ── Scalar keywords (lengths verbatim, in OpenPBR's unit) ────────────
    if (const auto it = format::scalarSetters.find(kw); it != format::scalarSetters.end()) {
        if (const auto f = format::asFloat(value)) {
            it->second(p, *f);
        }
        return true;
    }
    return false;
}

} // namespace

// ── Color space helpers ─────────────────────────────────────────────────────

namespace {

/// Parse a material color space token (ColorInterop interop ID:
/// "lin_rec709_scene" | "lin_rec2020_scene" | "lin_ap1_scene"). Unknown → nullopt.
[[nodiscard]] std::optional<MaterialColorSpace> parseMaterialColorSpace(std::string_view token) noexcept {
    if (token == "lin_rec709_scene") {
        return MaterialColorSpace::LinRec709;
    }
    if (token == "lin_rec2020_scene") {
        return MaterialColorSpace::LinRec2020;
    }
    if (token == "lin_ap1_scene") {
        return MaterialColorSpace::LinAcesCg;
    }
    return std::nullopt;
}

/// True when a color texture's declared space shares the primaries of the
/// material's declared color space. Encodings (sRGB OETF vs linear) may
/// differ — only the gamut must match. Data carries no primaries and is exempt.
[[nodiscard]] bool primariesMatch(TextureColorSpace tex, MaterialColorSpace mat) noexcept {
    switch (tex) {
    case TextureColorSpace::Data:
        return true;
    case TextureColorSpace::SrgbRec709Scene:
    case TextureColorSpace::LinRec709Scene:
        return mat == MaterialColorSpace::LinRec709;
    case TextureColorSpace::LinRec2020Scene:
        return mat == MaterialColorSpace::LinRec2020;
    case TextureColorSpace::LinAcesCgScene:
        return mat == MaterialColorSpace::LinAcesCg;
    }
    return false;
}

/// Enforce the one-color-space-per-material rule: every color texture must use
/// the primaries declared by the material's `colorspace`. Returns the name of
/// the first offending texture key, or nullopt when consistent.
///
/// Every map of the keyword table is checked, so a color map added to the
/// format is covered the moment it exists (subsurface and transmission maps
/// were once left out of a hand-written list). Data maps carry no primaries
/// and pass through primariesMatch.
[[nodiscard]] std::optional<std::string_view> findGamutMismatch(const MaterialDesc& p) noexcept {
    for (const auto& [key, slot] : format::texturePathSetters) {
        const TextureRef& ref = p.*slot;
        if (!ref.empty() && !primariesMatch(ref.colorSpace, p.inputColorSpace)) {
            return key;
        }
    }
    return std::nullopt;
}

} // namespace

// ── MaterialLibrary ───────────────────────────────────────────────────────

bool MaterialLibrary::load(const std::filesystem::path& path) {
    toml::table root;
    try {
        root = toml::parse_file(path.string());
    } catch (const toml::parse_error&) {
        return false;
    }

    // File-level defaults: input color space (`colorspace`, default lin_rec709)
    // and material model (`model`, default openpbr). Both may be overridden
    // per material.
    MaterialColorSpace defaultColorSpace = MaterialColorSpace::LinRec709;
    if (const auto cs = root["colorspace"].value<std::string>()) {
        if (const auto parsed = parseMaterialColorSpace(*cs)) {
            defaultColorSpace = *parsed;
        } else {
            std::cerr << "[aether] " << path.filename().string() << ": unknown colorspace \"" << *cs
                      << "\", using lin_rec709\n";
        }
    }
    std::string defaultModel{"openpbr"};
    if (const auto m = root["model"].value<std::string>()) {
        defaultModel = *m;
    }

    // Optional [meta] block: library-level agent context, lenient like the
    // scene's [meta] — absent or wrong-typed keys keep their defaults. [meta]
    // is reserved and never parsed as a material named "meta".
    m_meta = MaterialLibraryMeta{};
    if (const toml::table* meta = root["meta"].as_table()) {
        if (const auto v = (*meta)["schema"].value<std::string>()) {
            m_meta.schema = *v;
        }
        if (const auto v = (*meta)["version"].value<std::int64_t>()) {
            m_meta.version = static_cast<std::uint32_t>(*v);
        }
        if (const auto v = (*meta)["model"].value<std::string>()) {
            m_meta.model = *v;
        }
        if (const auto v = (*meta)["title"].value<std::string>()) {
            m_meta.title = *v;
        }
        if (const auto v = (*meta)["description"].value<std::string>()) {
            m_meta.description = *v;
        }
        if (const auto v = (*meta)["generator"].value<std::string>()) {
            m_meta.generator = *v;
        }
    }

    // Every top-level table except [meta] is a material named by its key.
    for (auto&& [key, node] : root) {
        const toml::table* matTbl = node.as_table();
        if (matTbl == nullptr) {
            continue; // skip scalar top-level keys (e.g. `colorspace`, `model`)
        }
        if (key.str() == "meta") {
            continue; // reserved library metadata table
        }

        MaterialDesc params;
        params.inputColorSpace = defaultColorSpace;
        params.model = defaultModel;
        for (auto&& [pKey, pNode] : *matTbl) {
            const std::string_view pk{pKey.str()};
            // Per-material overrides of the file-level defaults.
            if (pk == "colorspace") {
                if (const auto cs = pNode.value<std::string>()) {
                    if (const auto parsed = parseMaterialColorSpace(*cs)) {
                        params.inputColorSpace = *parsed;
                    } else {
                        std::cerr << "[aether] " << path.filename().string() << ": material \"" << key.str()
                                  << "\": unknown colorspace \"" << *cs << "\", keeping default\n";
                    }
                }
                continue;
            }
            if (pk == "model") {
                if (const auto m = pNode.value<std::string>()) {
                    params.model = *m;
                }
                continue;
            }
            if (pk == "description") {
                if (const auto d = pNode.value<std::string>()) {
                    params.description = *d;
                }
                continue;
            }
            // `tags`: an array of strings. Any other shape (not an array, or an element that is
            // not a string) leaves the default, the empty list, like every wrong-typed value.
            if (pk == "tags") {
                if (const toml::array* tags = pNode.as_array()) {
                    std::vector<std::string> parsed;
                    bool stringsOnly = true;
                    for (const toml::node& tag : *tags) {
                        if (const auto t = tag.value<std::string>()) {
                            parsed.push_back(*t);
                        } else {
                            stringsOnly = false;
                            break;
                        }
                    }
                    if (stringsOnly) {
                        params.tags = std::move(parsed);
                    }
                }
                continue;
            }
            if (!applyKw(params, pk, pNode)) {
                std::cerr << "[aether] " << path.filename().string() << ": material \"" << key.str()
                          << "\": unknown key \"" << pk << "\", ignoring - not an OpenPBR Surface 1.1.2 input\n";
            }
        }

        // Unknown material model: warn and skip — a renderer cannot interpret
        // parameters of a model it does not know.
        if (params.model != "openpbr") {
            std::cerr << "[aether] " << path.filename().string() << ": material \"" << key.str()
                      << "\": unknown model \"" << params.model << "\", skipping\n";
            continue;
        }

        // One color space per material: values and color textures must share
        // the declared primaries.
        if (const auto offending = findGamutMismatch(params)) {
            std::cerr << "[aether] " << path.filename().string() << ": material \"" << key.str() << "\": " << *offending
                      << " color space mixes primaries with the material colorspace, skipping\n";
            continue;
        }

        m_materials.insert_or_assign(std::string{key.str()}, params);
    }

    return true;
}

std::optional<MaterialDesc> MaterialLibrary::get(const std::string& name) const {
    const auto it = m_materials.find(name);
    return it != m_materials.end() ? std::optional{it->second} : std::nullopt;
}

MaterialDesc MaterialLibrary::getOrDefault(const std::string& name) const {
    return get(name).value_or(MaterialDesc{});
}

} // namespace aether
