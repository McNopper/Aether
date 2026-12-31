#include <algorithm>
#include <array>
#include <filesystem>
#include <fstream>
#include <gtest/gtest.h>
#include <set>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "aether/format/MaterialKwTables.hpp"
#include "aether/format/MaterialLibrary.hpp"

namespace {

std::filesystem::path assetsDir() {
    return std::filesystem::path{AETHER_ASSETS_DIR};
}

TEST(MaterialLibrary, LoadsCornellLibrary) {
    aether::MaterialLibrary lib;
    ASSERT_TRUE(lib.load(assetsDir() / "cornell.materials.toml"));
    EXPECT_FALSE(lib.empty());
    EXPECT_EQ(lib.size(), 9U);
}

TEST(MaterialLibrary, ResolvesNamedMaterials) {
    aether::MaterialLibrary lib;
    ASSERT_TRUE(lib.load(assetsDir() / "cornell.materials.toml"));

    EXPECT_TRUE(lib.get("WhiteWall").has_value());
    EXPECT_TRUE(lib.get("RedWall").has_value());
    EXPECT_TRUE(lib.get("Glass").has_value());
    EXPECT_FALSE(lib.get("DoesNotExist").has_value());
}

TEST(MaterialLibrary, GlassIsTransmissive) {
    aether::MaterialLibrary lib;
    ASSERT_TRUE(lib.load(assetsDir() / "cornell.materials.toml"));

    const auto glass = lib.get("Glass");
    ASSERT_TRUE(glass.has_value());
    EXPECT_GT(glass->transmission_weight, 0.0F);
}

TEST(MaterialLibrary, MetalsAreMetallic) {
    aether::MaterialLibrary lib;
    ASSERT_TRUE(lib.load(assetsDir() / "cornell.materials.toml"));

    const auto gold = lib.get("RoughGold");
    ASSERT_TRUE(gold.has_value());
    EXPECT_GT(gold->base_metalness, 0.5F);
}

TEST(MaterialLibrary, AreaLightEmits) {
    aether::MaterialLibrary lib;
    ASSERT_TRUE(lib.load(assetsDir() / "cornell.materials.toml"));

    const auto light = lib.get("AreaLight");
    ASSERT_TRUE(light.has_value());
    EXPECT_GT(light->emission_luminance, 0.0F);
}

TEST(MaterialLibrary, MissingFileFailsToLoad) {
    aether::MaterialLibrary lib;
    EXPECT_FALSE(lib.load(assetsDir() / "this_file_does_not_exist.materials.toml"));
    EXPECT_TRUE(lib.empty());
}

TEST(MaterialLibrary, GetOrDefaultReturnsDefaultForUnknown) {
    aether::MaterialLibrary lib;
    ASSERT_TRUE(lib.load(assetsDir() / "cornell.materials.toml"));

    const aether::MaterialDesc def = lib.getOrDefault("UnknownMaterialName");
    EXPECT_FLOAT_EQ(def.base_weight, 1.0F);
}

// Smoke test: every shipped .materials.toml must load and contain materials.
TEST(MaterialLibrary, AllShippedLibrariesLoad) {
    namespace fs = std::filesystem;
    std::size_t count = 0;
    for (const auto& entry : fs::recursive_directory_iterator(assetsDir())) {
        const auto& p = entry.path();
        if (p.extension() != ".toml" || !p.stem().string().ends_with(".materials")) {
            continue;
        }
        ++count;
        aether::MaterialLibrary lib;
        EXPECT_TRUE(lib.load(p)) << "failed to load " << p.string();
        EXPECT_FALSE(lib.empty()) << "no materials in " << p.string();
    }
    EXPECT_GT(count, 0U);
}

// ── Material model tag & per-material color space ───────────────────────────

// Writes a throwaway .materials.toml and loads it.
struct MaterialFixture {
    std::filesystem::path file;
    aether::MaterialLibrary lib;
    bool loaded = false;

    explicit MaterialFixture(std::string_view body) {
        namespace fs = std::filesystem;
        file = fs::temp_directory_path() / "aether_test.materials.toml";
        {
            std::ofstream out(file);
            out << body;
        }
        loaded = lib.load(file);
    }
    ~MaterialFixture() { std::filesystem::remove(file); }
};

TEST(MaterialLibrary, ModelDefaultsToOpenPbr) {
    MaterialFixture f{"[Mat]\nbase_color = [0.5, 0.5, 0.5]\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Mat");
    ASSERT_TRUE(mat.has_value());
    EXPECT_EQ(mat->model, "openpbr");
}

TEST(MaterialLibrary, OmittedCoatRoughnessUsesOpenPbrDefault) {
    // OpenPBR 1.1.2's omitted coat_roughness is zero, independently of coat_weight.
    MaterialFixture omitted{"[Coated]\ncoat_weight = 1.0\n"};
    ASSERT_TRUE(omitted.loaded);
    const auto mat = omitted.lib.get("Coated");
    ASSERT_TRUE(mat.has_value());
    EXPECT_FLOAT_EQ(mat->coat_roughness, 0.0F);

    // Pass-to-pass: an authored nondefault value must still survive the parser unchanged.
    MaterialFixture authored{"[Coated]\ncoat_roughness = 0.3\n"};
    ASSERT_TRUE(authored.loaded);
    const auto authored_mat = authored.lib.get("Coated");
    ASSERT_TRUE(authored_mat.has_value());
    EXPECT_FLOAT_EQ(authored_mat->coat_roughness, 0.3F);
}

TEST(MaterialLibrary, ModelFileLevelAndPerMaterialOverride) {
    MaterialFixture f{"model = \"openpbr\"\n"
                      "[A]\nbase_color = [0.5, 0.5, 0.5]\n"
                      "[B]\nmodel = \"openpbr\"\nbase_color = [0.5, 0.5, 0.5]\n"};
    ASSERT_TRUE(f.loaded);
    EXPECT_EQ(f.lib.size(), 2U);
    EXPECT_EQ(f.lib.get("A")->model, "openpbr");
    EXPECT_EQ(f.lib.get("B")->model, "openpbr");
}

TEST(MaterialLibrary, UnknownModelSkipsMaterial) {
    MaterialFixture f{"[Future]\nmodel = \"disney_v6\"\nbase_color = [0.5, 0.5, 0.5]\n"
                      "[Ok]\nbase_color = [0.5, 0.5, 0.5]\n"};
    ASSERT_TRUE(f.loaded);
    EXPECT_FALSE(f.lib.get("Future").has_value());
    EXPECT_TRUE(f.lib.get("Ok").has_value());
}

TEST(MaterialLibrary, PerMaterialColorSpaceOverride) {
    MaterialFixture f{"colorspace = \"lin_rec709_scene\"\n"
                      "[Wide]\ncolorspace = \"lin_rec2020_scene\"\nbase_color = [0.5, 0.5, 0.5]\n"
                      "[Narrow]\nbase_color = [0.5, 0.5, 0.5]\n"};
    ASSERT_TRUE(f.loaded);
    EXPECT_EQ(f.lib.get("Wide")->inputColorSpace, aether::MaterialColorSpace::LinRec2020);
    EXPECT_EQ(f.lib.get("Narrow")->inputColorSpace, aether::MaterialColorSpace::LinRec709);
}

TEST(MaterialLibrary, AcesCgFileMaterialAndTextureTokensAreAccepted) {
    MaterialFixture f{"colorspace = \"lin_ap1_scene\"\n"
                      "[Ap1]\n"
                      "map_base_color = \"t.png\"\n"
                      "map_base_color_colorspace = \"lin_ap1_scene\"\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Ap1");
    ASSERT_TRUE(mat.has_value());
    EXPECT_EQ(mat->inputColorSpace, aether::MaterialColorSpace::LinAcesCg);
    EXPECT_EQ(mat->map_base_color.colorSpace, aether::TextureColorSpace::LinAcesCgScene);
}

TEST(MaterialLibrary, AcesCgMaterialRejectsRec709ColorTexture) {
    MaterialFixture f{"[Mixed]\n"
                      "colorspace = \"lin_ap1_scene\"\n"
                      "map_base_color = \"t.png\"\n"
                      "map_base_color_colorspace = \"lin_rec709_scene\"\n"};
    ASSERT_TRUE(f.loaded);
    EXPECT_FALSE(f.lib.get("Mixed").has_value());
}

TEST(MaterialLibrary, MixedPrimariesPerMaterialIsRejected) {
    // Rec.2020 material with a Rec.709-encoded color texture → gamut mixing.
    MaterialFixture f{"[Mixed]\n"
                      "colorspace = \"lin_rec2020_scene\"\n"
                      "map_base_color = \"t.png\"\n"
                      "map_base_color_colorspace = \"srgb_rec709_scene\"\n"};
    ASSERT_TRUE(f.loaded);
    EXPECT_FALSE(f.lib.get("Mixed").has_value());
}

TEST(MaterialLibrary, MatchingPrimariesWithEncodedTextureIsAccepted) {
    // sRGB-encoded Rec.709 texture in a lin_rec709_scene material: same
    // primaries, different encoding — allowed. Data maps are always exempt.
    MaterialFixture f{"[Ok]\n"
                      "colorspace = \"lin_rec709_scene\"\n"
                      "map_base_color = \"t.png\"\n"
                      "map_base_color_colorspace = \"srgb_rec709_scene\"\n"
                      "map_geometry_normal = \"n.png\"\n"
                      "map_geometry_normal_colorspace = \"data\"\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Ok");
    ASSERT_TRUE(mat.has_value());
    EXPECT_EQ(mat->map_base_color.colorSpace, aether::TextureColorSpace::SrgbRec709Scene);
    EXPECT_EQ(mat->map_geometry_normal.colorSpace, aether::TextureColorSpace::Data);
}

// OpenPBR Surface 1.1.2: name, type, default and unit of every input, stored verbatim.

TEST(MaterialLibrary, DefaultsAreTheOpenPbrOnes) {
    // The specification's Parameter reference: subsurface_radius 1 (cm), transmission_depth 0 (cm),
    // thin_film_thickness 0.5 (um), coat_roughness 0, and the unperturbed geometry vectors.
    const aether::MaterialDesc mat;
    EXPECT_FLOAT_EQ(mat.subsurface_radius, 1.0F);
    EXPECT_FLOAT_EQ(mat.transmission_depth, 0.0F);
    EXPECT_FLOAT_EQ(mat.thin_film_thickness, 0.5F);
    EXPECT_FLOAT_EQ(mat.coat_roughness, 0.0F);
    EXPECT_FLOAT_EQ(mat.geometry_normal.z, 0.0F);
    EXPECT_FLOAT_EQ(mat.geometry_coat_tangent.x, 0.0F);
    // A consumer working in metres and nanometres converts on load with exactly these factors.
    EXPECT_FLOAT_EQ(mat.subsurface_radius * aether::kMetresPerOpenPbrLength, 0.01F);
    EXPECT_FLOAT_EQ(mat.thin_film_thickness * aether::kNanometresPerOpenPbrThickness, 500.0F);
}

TEST(MaterialLibrary, LengthsAreStoredVerbatim) {
    // Aether does not rescale an OpenPBR parameter, whatever unit a renderer works in: 2 stays the
    // 2 cm of the file.
    MaterialFixture f{"[Honey]\ntransmission_depth = 2.0\nsubsurface_radius = 0.49686\nthin_film_thickness = 0.42\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Honey");
    ASSERT_TRUE(mat.has_value());
    EXPECT_FLOAT_EQ(mat->transmission_depth, 2.0F);
    EXPECT_FLOAT_EQ(mat->subsurface_radius, 0.49686F);
    EXPECT_FLOAT_EQ(mat->thin_film_thickness, 0.42F);
}

TEST(MaterialLibrary, VectorInputsAreStoredVerbatim) {
    // The four vector3 inputs are values like every other input: world-space, the zero vector
    // being the unperturbed normal / tangent of the geometry.
    MaterialFixture f{"[Tilted]\ngeometry_normal = [0.0, 0.6, 0.8]\ngeometry_coat_tangent = [1.0, 0.0, 0.0]\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Tilted");
    ASSERT_TRUE(mat.has_value());
    EXPECT_FLOAT_EQ(mat->geometry_normal.y, 0.6F);
    EXPECT_FLOAT_EQ(mat->geometry_normal.z, 0.8F);
    EXPECT_FLOAT_EQ(mat->geometry_coat_tangent.x, 1.0F);
    // The inputs the file does not author keep their default.
    EXPECT_FLOAT_EQ(mat->geometry_tangent.x, 0.0F);
    EXPECT_FLOAT_EQ(mat->geometry_coat_normal.z, 0.0F);
}

TEST(MaterialLibrary, TextureKeysAreNamedAfterTheirInput) {
    // `map_` followed by the OpenPBR input name; there is no renderer-named alias.
    MaterialFixture f{"[Textured]\nmap_geometry_normal = \"n.png\"\nmap_geometry_coat_tangent = \"ct.png\"\n"
                      "map_specular_roughness = \"r.png\"\nmap_base_metalness = \"m.png\"\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Textured");
    ASSERT_TRUE(mat.has_value());
    EXPECT_EQ(mat->map_geometry_normal.path, "n.png");
    EXPECT_EQ(mat->map_geometry_coat_tangent.path, "ct.png");
    EXPECT_EQ(mat->map_specular_roughness.path, "r.png");
    EXPECT_EQ(mat->map_base_metalness.path, "m.png");
}

TEST(MaterialLibrary, KeyThatIsNotAnOpenPbrInputIsIgnored) {
    // A key OpenPBR does not define is reported by the loader (on stderr) and ignored, so nothing
    // in the material carries it. emission_as_light_source was such a key until it was removed,
    // and so was the renderer's name for the normal map, spelled in two parts below so that no
    // rename of the real keys touches this test.
    MaterialFixture f{"[Lamp]\nemission_luminance = 10.0\nemission_as_light_source = false\nmap_"
                      "normal = \"old.png\"\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Lamp");
    ASSERT_TRUE(mat.has_value());
    EXPECT_FLOAT_EQ(mat->emission_luminance, 10.0F);
    EXPECT_TRUE(mat->map_geometry_normal.empty());
}

// ── Keyword-table pairing invariant ─────────────────────────────────────────

// The texture-path and colorspace dispatch tables (MaterialKwTables.hpp) must
// pair perfectly: equal counts, every `map_X` slot key has a `map_X_colorspace`
// sibling targeting the SAME slot with an aligned warning label, and no
// orphan on either side. A drifted pair would silently accept a texture path
// whose colorspace can never be declared — or declare one for a dead slot.
TEST(MaterialLibrary, KwTablePairingInvariant) {
    ASSERT_EQ(aether::format::texturePathSetters.size(), aether::format::colorspaceSetters.size())
        << "texture-path and colorspace keyword tables must have equal counts";

    constexpr std::string_view kColorspaceSuffix = "_colorspace";
    for (const auto& [key, slot] : aether::format::texturePathSetters) {
        const std::string colorspaceKey = std::string{key} + "_colorspace";
        const auto it = aether::format::colorspaceSetters.find(colorspaceKey);
        ASSERT_NE(it, aether::format::colorspaceSetters.end()) << "missing colorspace sibling for " << key;
        EXPECT_EQ(it->second.slot, slot) << "colorspace sibling of " << key << " targets a different slot";
        EXPECT_EQ(it->second.label, key) << "colorspace sibling of " << key << " carries a stale warning label";
    }
    for (const auto& entry : aether::format::colorspaceSetters) {
        std::string base{entry.first};
        ASSERT_TRUE(base.ends_with(kColorspaceSuffix)) << "not a colorspace key: " << entry.first;
        base.resize(base.size() - kColorspaceSuffix.size());
        EXPECT_NE(aether::format::texturePathSetters.find(base), aether::format::texturePathSetters.end())
            << "colorspace key without a texture-path sibling: " << entry.first;
    }
}

// ── The maps of every OpenPBR input ─────────────────────────────────────────

namespace {

/// The names of the 41 OpenPBR inputs, from the four value tables of the parser.
std::set<std::string_view> inputNames() {
    std::set<std::string_view> names;
    for (const auto& entry : aether::format::colorSetters) {
        names.insert(entry.first);
    }
    for (const auto& entry : aether::format::vectorSetters) {
        names.insert(entry.first);
    }
    for (const auto& entry : aether::format::boolSetters) {
        names.insert(entry.first);
    }
    for (const auto& entry : aether::format::scalarSetters) {
        names.insert(entry.first);
    }
    return names;
}

/// The maps that default to the sRGB Rec.709 encoding: the colour inputs, except the two
/// color3 inputs that are data (transmission_scatter, subsurface_radius_scale).
constexpr std::string_view kColorMaps[] = {
    "map_base_color",
    "map_emission_color",
    "map_subsurface_color",
    "map_transmission_color",
    "map_specular_color",
    "map_coat_color",
    "map_fuzz_color",
};

bool isColorMap(std::string_view key) {
    return std::find(std::begin(kColorMaps), std::end(kColorMaps), key) != std::end(kColorMaps);
}

} // namespace

TEST(MaterialLibrary, EveryInputButTheBooleanTakesAMap) {
    // OpenPBR Surface 1.1.2 marks every input texturable but geometry_thin_walled, a Boolean.
    // Each of the other forty inputs has `map_` + its OpenPBR name, and map_orm is the one
    // packed key that is not an input's name.
    const auto inputs = inputNames();
    ASSERT_EQ(inputs.size(), 41U);
    ASSERT_EQ(aether::format::texturePathSetters.size(), 41U);
    std::set<std::string_view> mapped;
    for (const auto& [key, slot] : aether::format::texturePathSetters) {
        EXPECT_NE(slot, nullptr) << key;
        if (key == "map_orm") {
            continue;
        }
        ASSERT_TRUE(key.starts_with("map_")) << key;
        const std::string_view input = key.substr(4);
        EXPECT_TRUE(inputs.contains(input)) << key << " is not named after an OpenPBR input";
        mapped.insert(input);
    }
    const std::set<std::string_view> withoutBoolean = [&inputs] {
        auto rest = inputs;
        rest.erase("geometry_thin_walled");
        return rest;
    }();
    EXPECT_EQ(mapped, withoutBoolean) << "the inputs without a map";
}

TEST(MaterialLibrary, EveryInputMapParsesItsPathAndColorSpace) {
    // Table-driven: the library is written from the keyword table itself, so a map added to the
    // format without a test of its own is still parsed here. The tokens are the three a Rec.709
    // material may declare: data, the sRGB encoding and linear Rec.709.
    constexpr std::array<std::string_view, 3> tokens{"data", "srgb_rec709_scene", "lin_rec709_scene"};
    constexpr std::array<aether::TextureColorSpace, 3> spaces{aether::TextureColorSpace::Data,
                                                              aether::TextureColorSpace::SrgbRec709Scene,
                                                              aether::TextureColorSpace::LinRec709Scene};
    std::string body = "[Everything]\n";
    std::size_t i = 0;
    for (const auto& [key, slot] : aether::format::texturePathSetters) {
        body += key;
        body += " = \"";
        body += key;
        body += ".png\"\n";
        body += key;
        body += "_colorspace = \"";
        body += tokens[i % tokens.size()];
        body += "\"\n";
        ++i;
    }
    MaterialFixture f{body};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Everything");
    ASSERT_TRUE(mat.has_value());
    i = 0;
    for (const auto& [key, slot] : aether::format::texturePathSetters) {
        SCOPED_TRACE(key);
        const aether::TextureRef& ref = (*mat).*slot;
        EXPECT_EQ(ref.path, std::string{key} + ".png");
        EXPECT_EQ(ref.colorSpace, spaces[i % spaces.size()]);
        ++i;
    }
}

TEST(MaterialLibrary, MapDefaultsAreEmptyAndColorMapsDefaultToSrgb) {
    // No map is bound by default; a colour map is declared sRGB Rec.709 unless the file says
    // otherwise, every other map is data.
    const aether::MaterialDesc mat;
    for (const auto& [key, slot] : aether::format::texturePathSetters) {
        SCOPED_TRACE(key);
        const aether::TextureRef& ref = mat.*slot;
        EXPECT_TRUE(ref.empty());
        EXPECT_EQ(ref.colorSpace,
                  isColorMap(key) ? aether::TextureColorSpace::SrgbRec709Scene : aether::TextureColorSpace::Data);
    }
}

TEST(MaterialLibrary, MapOfTheWrongTypeLeavesTheDefault) {
    // A map path is a string and a color space is a token: any other TOML type keeps the default,
    // exactly like a wrong-typed scalar input, and never fails the load.
    MaterialFixture f{"[Wrong]\n"
                      "map_specular_color = [1.0, 0.0, 0.0]\n"
                      "map_coat_ior = 1.5\n"
                      "map_base_weight = true\n"
                      "map_specular_color_colorspace = 1.0\n"
                      "map_coat_ior_colorspace = \"pal\"\n"
                      "map_fuzz_color = \"f.png\"\n"
                      "map_fuzz_color_colorspace = \"lin_rec709_scene\"\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Wrong");
    ASSERT_TRUE(mat.has_value());
    EXPECT_TRUE(mat->map_specular_color.empty());
    EXPECT_TRUE(mat->map_coat_ior.empty());
    EXPECT_TRUE(mat->map_base_weight.empty());
    EXPECT_EQ(mat->map_specular_color.colorSpace, aether::TextureColorSpace::SrgbRec709Scene);
    EXPECT_EQ(mat->map_coat_ior.colorSpace, aether::TextureColorSpace::Data);
    EXPECT_EQ(mat->map_fuzz_color.path, "f.png");
    EXPECT_EQ(mat->map_fuzz_color.colorSpace, aether::TextureColorSpace::LinRec709Scene);
}

TEST(MaterialLibrary, BooleanInputHasNoMap) {
    // geometry_thin_walled is a Boolean: a texture for it is not an OpenPBR input and is ignored
    // like every unknown key (spelled in two parts so that no rename of the real keys touches it).
    MaterialFixture f{"[Shell]\ngeometry_thin_walled = true\nmap_"
                      "geometry_thin_walled = \"x.png\"\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Shell");
    ASSERT_TRUE(mat.has_value());
    EXPECT_TRUE(mat->geometry_thin_walled);
    for (const auto& [key, slot] : aether::format::texturePathSetters) {
        EXPECT_TRUE(((*mat).*slot).empty()) << key;
    }
}

TEST(MaterialLibrary, EveryColorMapIsHeldToTheMaterialPrimaries) {
    // Negative controls of the one-colour-space rule for the colour maps that had no check:
    // subsurface, transmission and the new specular, coat and fuzz colour maps, each declared
    // with its sRGB default inside a Rec.2020 material, skip the material.
    for (const std::string_view key : kColorMaps) {
        if (key == "map_base_color" || key == "map_emission_color") {
            continue; // covered by MixedPrimariesPerMaterialIsRejected and AcesCgMaterialRejectsRec709ColorTexture
        }
        SCOPED_TRACE(key);
        const std::string body =
            std::string{"[Wide]\ncolorspace = \"lin_rec2020_scene\"\n"} + std::string{key} + " = \"t.png\"\n";
        MaterialFixture f{body};
        ASSERT_TRUE(f.loaded);
        EXPECT_FALSE(f.lib.get("Wide").has_value()) << "a Rec.709 color map passed in a Rec.2020 material";

        // Positive control: the same map declared in the material's primaries is accepted.
        const std::string matching = std::string{"[Wide]\ncolorspace = \"lin_rec2020_scene\"\n"} + std::string{key} +
                                     " = \"t.png\"\n" + std::string{key} + "_colorspace = \"lin_rec2020_scene\"\n";
        MaterialFixture g{matching};
        ASSERT_TRUE(g.loaded);
        const auto mat = g.lib.get("Wide");
        ASSERT_TRUE(mat.has_value());
        EXPECT_EQ(((*mat).*aether::format::texturePathSetters.find(key)->second).colorSpace,
                  aether::TextureColorSpace::LinRec2020Scene);
    }
    // Pass-to-pass: the same colour maps with their sRGB default are accepted in a Rec.709 material.
    std::string body{"[Narrow]\n"};
    for (const std::string_view key : kColorMaps) {
        body += key;
        body += " = \"t.png\"\n";
    }
    MaterialFixture f{body};
    ASSERT_TRUE(f.loaded);
    EXPECT_TRUE(f.lib.get("Narrow").has_value());
}

TEST(MaterialLibrary, DataMapsAreExemptFromThePrimariesRule) {
    // Data carries no primaries: the data maps, including the color3 input subsurface_radius_scale,
    // are accepted in any material. A map that declares a colour space is held to it, whatever its
    // default: subsurface_radius_scale declared sRGB in a Rec.2020 material skips the material.
    MaterialFixture f{"[Wide]\n"
                      "colorspace = \"lin_rec2020_scene\"\n"
                      "map_subsurface_radius_scale = \"r.png\"\n"
                      "map_transmission_scatter = \"s.png\"\n"
                      "map_base_weight = \"w.png\"\n"
                      "map_specular_ior = \"i.png\"\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Wide");
    ASSERT_TRUE(mat.has_value());
    EXPECT_EQ(mat->map_subsurface_radius_scale.colorSpace, aether::TextureColorSpace::Data);
    EXPECT_EQ(mat->map_transmission_scatter.colorSpace, aether::TextureColorSpace::Data);

    MaterialFixture g{"[Wide]\n"
                      "colorspace = \"lin_rec2020_scene\"\n"
                      "map_subsurface_radius_scale = \"r.png\"\n"
                      "map_subsurface_radius_scale_colorspace = \"srgb_rec709_scene\"\n"};
    ASSERT_TRUE(g.loaded);
    EXPECT_FALSE(g.lib.get("Wide").has_value());
}

// ── Library metadata ([meta] block and per-material description) ────────────

TEST(MaterialLibrary, LibraryMetaLandsAndIsNotAMaterial) {
    MaterialFixture f{"model = \"openpbr\"\n"
                      "[meta]\n"
                      "title = \"Studio Library\"\n"
                      "description = \"Shared studio materials\"\n"
                      "generator = \"hand/1.0\"\n"
                      "version = 3\n"
                      "[Wall]\n"
                      "description = \"Matte white plaster\"\n"
                      "base_color = [0.5, 0.5, 0.5]\n"};
    ASSERT_TRUE(f.loaded);
    EXPECT_EQ(f.lib.size(), 1U) << "[meta] must not create a material named meta";
    EXPECT_FALSE(f.lib.get("meta").has_value());
    const auto& meta = f.lib.meta();
    EXPECT_EQ(meta.schema, "aether-materials");
    EXPECT_EQ(meta.version, 3U);
    EXPECT_EQ(meta.model, "openpbr");
    EXPECT_EQ(meta.title, "Studio Library");
    EXPECT_EQ(meta.description, "Shared studio materials");
    EXPECT_EQ(meta.generator, "hand/1.0");

    const auto wall = f.lib.get("Wall");
    ASSERT_TRUE(wall.has_value());
    EXPECT_EQ(wall->description, "Matte white plaster");
    EXPECT_FLOAT_EQ(wall->base_color.x, 0.5F);
}

TEST(MaterialLibrary, LibraryMetaAbsentUsesDefaults) {
    MaterialFixture f{"[Plain]\nbase_weight = 0.5\n"};
    ASSERT_TRUE(f.loaded);
    const auto& meta = f.lib.meta();
    EXPECT_EQ(meta.schema, "aether-materials");
    EXPECT_EQ(meta.version, 1U);
    EXPECT_EQ(meta.model, "openpbr");
    EXPECT_TRUE(meta.title.empty());
    EXPECT_TRUE(meta.description.empty());
    EXPECT_TRUE(meta.generator.empty());
    const auto mat = f.lib.get("Plain");
    ASSERT_TRUE(mat.has_value());
    EXPECT_TRUE(mat->description.empty());
}

TEST(MaterialLibrary, LibraryMetaAndDescriptionAreLenient) {
    // Wrong-typed meta keys and a non-string material description keep their
    // defaults and never fail the load or drop the material's parameters.
    MaterialFixture f{"[meta]\n"
                      "title = 42\n"
                      "version = \"three\"\n"
                      "description = [1, 2]\n"
                      "[Mat]\n"
                      "description = 7\n"
                      "specular_roughness = 0.25\n"};
    ASSERT_TRUE(f.loaded);
    const auto& meta = f.lib.meta();
    EXPECT_TRUE(meta.title.empty());
    EXPECT_EQ(meta.version, 1U);
    EXPECT_TRUE(meta.description.empty());
    const auto mat = f.lib.get("Mat");
    ASSERT_TRUE(mat.has_value());
    EXPECT_TRUE(mat->description.empty());
    EXPECT_FLOAT_EQ(mat->specular_roughness, 0.25F);
}

// ── Material tags ──────────────────────────────────────────────────────────

TEST(MaterialLibrary, TagsAreAnArrayOfStrings) {
    MaterialFixture f{"[Lamp]\n"
                      "description = \"A lamp\"\n"
                      "tags = [\"emissive\", \"props\", \"kitchen\"]\n"
                      "emission_luminance = 10.0\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Lamp");
    ASSERT_TRUE(mat.has_value());
    EXPECT_EQ(mat->tags, (std::vector<std::string>{"emissive", "props", "kitchen"}));
    EXPECT_EQ(mat->description, "A lamp");
    EXPECT_FLOAT_EQ(mat->emission_luminance, 10.0F);
}

TEST(MaterialLibrary, TagsDefaultToEmpty) {
    MaterialFixture f{"[Plain]\nbase_weight = 0.5\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Plain");
    ASSERT_TRUE(mat.has_value());
    EXPECT_TRUE(mat->tags.empty());
}

TEST(MaterialLibrary, TagsOfTheWrongShapeKeepTheDefault) {
    // Like every wrong-typed value: a tags key that is not an array of strings leaves the empty
    // list, never fails the load and never drops the material's parameters.
    for (const std::string_view body : {
             "[A]\ntags = \"props\"\n",
             "[A]\ntags = 3\n",
             "[A]\ntags = [\"props\", 3]\n",
             "[A]\ntags = [1.5]\n",
             "[A]\ntags = { name = \"props\" }\n",
         }) {
        SCOPED_TRACE(body);
        MaterialFixture f{std::string{body} + "specular_roughness = 0.25\n"};
        ASSERT_TRUE(f.loaded);
        const auto mat = f.lib.get("A");
        ASSERT_TRUE(mat.has_value());
        EXPECT_TRUE(mat->tags.empty());
        EXPECT_FLOAT_EQ(mat->specular_roughness, 0.25F);
    }
    // An empty array is an empty tag list.
    MaterialFixture empty{"[A]\ntags = []\n"};
    ASSERT_TRUE(empty.loaded);
    EXPECT_TRUE(empty.lib.get("A")->tags.empty());
}

// ── Per-map texture metadata: UV transform, wrap, filter, projection ───────

namespace {

/// A material table with every metadata key of every map set to a non-default value that
/// differs per key, written from the keyword tables themselves (table-driven, like
/// EveryInputMapParsesItsPathAndColorSpace).
std::string metadataBody() {
    std::string body = "[Textured]\n";
    std::size_t i = 0;
    for (const auto& [key, slot] : aether::format::texturePathSetters) {
        static_cast<void>(slot);
        body += key;
        body += " = \"t.png\"\n";
        for (const aether::format::TextureMetadataKind& kind : aether::format::textureMetadataKinds) {
            body += key;
            body += kind.suffix;
            body += " = ";
            // Rotations differ per map so a value landing in the wrong slot is seen.
            if (kind.label == "uv_scale") {
                body += "[" + std::to_string(2 + i) + ".0, 3.0]";
            } else if (kind.label == "uv_rotation") {
                body += std::to_string(10 + i) + ".5";
            } else if (kind.label == "uv_translation") {
                body += "[0.25, " + std::to_string(i) + ".5]";
            } else if (kind.label == "wrap_u") {
                body += "\"mirror\"";
            } else if (kind.label == "wrap_v") {
                body += "\"border\"";
            } else if (kind.label == "filter") {
                body += "\"nearest\"";
            } else {
                body += "\"box\"";
            }
            body += "\n";
        }
        ++i;
    }
    return body;
}

} // namespace

TEST(MaterialLibrary, MapMetadataDefaultsAreTheIdentityLookup) {
    // The defaults sample every map as before the metadata keys existed: no UV transform, the
    // texture coordinates of the mesh, repeat on both axes, linear filtering.
    const aether::MaterialDesc mat;
    for (const auto& [key, slot] : aether::format::texturePathSetters) {
        SCOPED_TRACE(key);
        const aether::TextureRef& ref = mat.*slot;
        EXPECT_FLOAT_EQ(ref.uvScale.x, 1.0F);
        EXPECT_FLOAT_EQ(ref.uvScale.y, 1.0F);
        EXPECT_FLOAT_EQ(ref.uvRotation, 0.0F);
        EXPECT_FLOAT_EQ(ref.uvTranslation.x, 0.0F);
        EXPECT_FLOAT_EQ(ref.uvTranslation.y, 0.0F);
        EXPECT_EQ(ref.wrapU, aether::TextureWrap::Repeat);
        EXPECT_EQ(ref.wrapV, aether::TextureWrap::Repeat);
        EXPECT_EQ(ref.filter, aether::TextureFilter::Linear);
        EXPECT_EQ(ref.projection, aether::TextureProjection::UV);
    }
}

TEST(MaterialLibrary, EveryMapParsesItsMetadata) {
    MaterialFixture f{metadataBody()};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Textured");
    ASSERT_TRUE(mat.has_value());
    std::size_t i = 0;
    for (const auto& [key, slot] : aether::format::texturePathSetters) {
        SCOPED_TRACE(key);
        const aether::TextureRef& ref = (*mat).*slot;
        EXPECT_EQ(ref.path, "t.png");
        EXPECT_FLOAT_EQ(ref.uvScale.x, 2.0F + static_cast<float>(i));
        EXPECT_FLOAT_EQ(ref.uvScale.y, 3.0F);
        EXPECT_FLOAT_EQ(ref.uvRotation, 10.5F + static_cast<float>(i));
        EXPECT_FLOAT_EQ(ref.uvTranslation.x, 0.25F);
        EXPECT_FLOAT_EQ(ref.uvTranslation.y, 0.5F + static_cast<float>(i));
        EXPECT_EQ(ref.wrapU, aether::TextureWrap::Mirror);
        EXPECT_EQ(ref.wrapV, aether::TextureWrap::Border);
        EXPECT_EQ(ref.filter, aether::TextureFilter::Nearest);
        EXPECT_EQ(ref.projection, aether::TextureProjection::Box);
        ++i;
    }
}

TEST(MaterialLibrary, MetadataTokensAreTheContractedOnes) {
    // Every token of the three enumerations parses, and nothing else does.
    for (const auto& [token, wrap] : std::array<std::pair<std::string_view, aether::TextureWrap>, 4>{{
             {"repeat", aether::TextureWrap::Repeat},
             {"clamp", aether::TextureWrap::Clamp},
             {"border", aether::TextureWrap::Border},
             {"mirror", aether::TextureWrap::Mirror},
         }}) {
        EXPECT_EQ(aether::parseTextureWrap(token), wrap);
    }
    EXPECT_EQ(aether::parseTextureFilter("linear"), aether::TextureFilter::Linear);
    EXPECT_EQ(aether::parseTextureFilter("nearest"), aether::TextureFilter::Nearest);
    for (const auto& [token, projection] : std::array<std::pair<std::string_view, aether::TextureProjection>, 4>{{
             {"uv", aether::TextureProjection::UV},
             {"box", aether::TextureProjection::Box},
             {"sphere", aether::TextureProjection::Sphere},
             {"tube", aether::TextureProjection::Tube},
         }}) {
        EXPECT_EQ(aether::parseTextureProjection(token), projection);
    }
    for (const std::string_view token : {"Repeat", "tile", "wrap", "clamp_to_edge", ""}) {
        EXPECT_FALSE(aether::parseTextureWrap(token).has_value()) << token;
    }
    for (const std::string_view token : {"Linear", "cubic", "point", ""}) {
        EXPECT_FALSE(aether::parseTextureFilter(token).has_value()) << token;
    }
    for (const std::string_view token : {"UV", "BOX", "planar", "triplanar", ""}) {
        EXPECT_FALSE(aether::parseTextureProjection(token).has_value()) << token;
    }
}

TEST(MaterialLibrary, MetadataOfTheWrongTypeKeepsTheDefault) {
    // A transform component is two numbers or one number, a token is a string: any other TOML
    // type keeps the slot's default, exactly like a wrong-typed colorspace token, and never
    // fails the load.
    MaterialFixture f{"[Wrong]\n"
                      "map_base_color = \"c.png\"\n"
                      "map_base_color_uv_scale = 2.0\n"
                      "map_base_color_uv_rotation = [10.0]\n"
                      "map_base_color_uv_translation = [0.1, 0.2, 0.3]\n"
                      "map_base_color_wrap_u = 1\n"
                      "map_base_color_wrap_v = true\n"
                      "map_base_color_filter = [\"nearest\"]\n"
                      "map_base_color_projection = { kind = \"box\" }\n"};
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Wrong");
    ASSERT_TRUE(mat.has_value());
    const aether::TextureRef& ref = mat->map_base_color;
    EXPECT_EQ(ref.path, "c.png");
    EXPECT_FLOAT_EQ(ref.uvScale.x, 1.0F);
    EXPECT_FLOAT_EQ(ref.uvRotation, 0.0F);
    EXPECT_FLOAT_EQ(ref.uvTranslation.y, 0.0F);
    EXPECT_EQ(ref.wrapU, aether::TextureWrap::Repeat);
    EXPECT_EQ(ref.wrapV, aether::TextureWrap::Repeat);
    EXPECT_EQ(ref.filter, aether::TextureFilter::Linear);
    EXPECT_EQ(ref.projection, aether::TextureProjection::UV);
}

TEST(MaterialLibrary, UnknownMetadataTokenKeepsTheDefaultAndIsReported) {
    // An invalid token is reported like an invalid colourspace token: the default stays.
    testing::internal::CaptureStderr();
    MaterialFixture f{"[Tokens]\n"
                      "map_base_color = \"c.png\"\n"
                      "map_base_color_wrap_u = \"tile\"\n"
                      "map_base_color_filter = \"cubic\"\n"
                      "map_base_color_projection = \"planar\"\n"
                      "map_base_color_uv_scale = [2.0, 3.0]\n"};
    const std::string captured = testing::internal::GetCapturedStderr();
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Tokens");
    ASSERT_TRUE(mat.has_value());
    const aether::TextureRef& ref = mat->map_base_color;
    EXPECT_EQ(ref.wrapU, aether::TextureWrap::Repeat);
    EXPECT_EQ(ref.filter, aether::TextureFilter::Linear);
    EXPECT_EQ(ref.projection, aether::TextureProjection::UV);
    // A valid value in the same material is applied.
    EXPECT_FLOAT_EQ(ref.uvScale.x, 2.0F);
    EXPECT_NE(captured.find("unsupported wrap_u \"tile\" for map_base_color"), std::string::npos) << captured;
    EXPECT_NE(captured.find("unsupported filter \"cubic\" for map_base_color"), std::string::npos) << captured;
    EXPECT_NE(captured.find("unsupported projection \"planar\" for map_base_color"), std::string::npos) << captured;
}

TEST(MaterialLibrary, MetadataSuffixWithoutItsMapIsAnUnknownKey) {
    // The pairing rule of the colorspace key: a metadata suffix is a key only behind a key of
    // the texture-path table. Behind anything else it is an unknown key — reported and ignored,
    // and no slot of the material is touched.
    testing::internal::CaptureStderr();
    MaterialFixture f{"[Orphan]\n"
                      "map_bogus_uv_scale = [2.0, 2.0]\n"
                      "base_color_wrap_u = \"clamp\"\n"
                      "geometry_thin_walled_projection = \"box\"\n"
                      "map_"
                      "geometry_thin_walled_filter = \"nearest\"\n"
                      "map_base_color = \"c.png\"\n"};
    const std::string captured = testing::internal::GetCapturedStderr();
    ASSERT_TRUE(f.loaded);
    const auto mat = f.lib.get("Orphan");
    ASSERT_TRUE(mat.has_value());
    EXPECT_EQ(mat->map_base_color.path, "c.png");
    for (const auto& [key, slot] : aether::format::texturePathSetters) {
        SCOPED_TRACE(key);
        const aether::TextureRef& ref = (*mat).*slot;
        EXPECT_FLOAT_EQ(ref.uvScale.x, 1.0F);
        EXPECT_EQ(ref.wrapU, aether::TextureWrap::Repeat);
        EXPECT_EQ(ref.filter, aether::TextureFilter::Linear);
        EXPECT_EQ(ref.projection, aether::TextureProjection::UV);
    }
    for (const std::string_view key : {"map_bogus_uv_scale",
                                       "base_color_wrap_u",
                                       "geometry_thin_walled_projection",
                                       "map_geometry_thin_walled_filter"}) {
        EXPECT_NE(captured.find("unknown key \"" + std::string{key} + "\""), std::string::npos) << captured;
    }
}

TEST(MaterialLibrary, MetadataKeysPairWithEveryTextureKey) {
    // Every texture-path key carries every metadata kind: composed, the key parses without a
    // report, for all forty-one maps and seven kinds, with a value of the kind's type.
    const auto valueOf = [](const aether::format::TextureMetadataKind& kind) -> std::string {
        if (kind.label == "uv_scale" || kind.label == "uv_translation") {
            return " = [2.0, 2.0]\n";
        }
        if (kind.label == "uv_rotation") {
            return " = 1.0\n";
        }
        if (kind.label == "wrap_u" || kind.label == "wrap_v") {
            return " = \"clamp\"\n";
        }
        return kind.label == "filter" ? " = \"nearest\"\n" : " = \"box\"\n";
    };
    for (const aether::format::TextureMetadataKind& kind : aether::format::textureMetadataKinds) {
        std::string body = "[All]\n";
        for (const auto& [key, slot] : aether::format::texturePathSetters) {
            static_cast<void>(slot);
            body += key;
            body += " = \"t.png\"\n";
            body += key;
            body += kind.suffix;
            body += valueOf(kind);
        }
        SCOPED_TRACE(kind.label);
        testing::internal::CaptureStderr();
        MaterialFixture f{body};
        const std::string captured = testing::internal::GetCapturedStderr();
        ASSERT_TRUE(f.loaded);
        EXPECT_TRUE(captured.empty()) << captured;
        ASSERT_TRUE(f.lib.get("All").has_value());
    }
    // The kinds are seven distinct suffixes, each with its leading underscore, named by its label.
    std::set<std::string_view> suffixes;
    for (const aether::format::TextureMetadataKind& kind : aether::format::textureMetadataKinds) {
        const std::string_view suffix = kind.suffix;
        EXPECT_TRUE(suffixes.insert(suffix).second) << "duplicate metadata suffix " << suffix;
        EXPECT_EQ(suffix.substr(0, 1), "_");
        EXPECT_EQ(kind.label, suffix.substr(1));
        EXPECT_NE(kind.set, nullptr);
    }
    EXPECT_EQ(suffixes.size(), 7U);
}
TEST(MaterialLibrary, RotationIsStoredInDegreesVerbatim) {
    MaterialFixture f{"[Turned]\nmap_base_color = \"c.png\"\nmap_base_color_uv_rotation = -37.5\n"};
    ASSERT_TRUE(f.loaded);
    EXPECT_FLOAT_EQ(f.lib.get("Turned")->map_base_color.uvRotation, -37.5F);
    // A map without metadata keeps the default next to one with metadata, in the same material.
    MaterialFixture g{
        "[Mixed]\nmap_base_color = \"c.png\"\nmap_base_color_uv_scale = [4.0, 4.0]\nmap_orm = \"o.png\"\n"};
    ASSERT_TRUE(g.loaded);
    const auto mixed = g.lib.get("Mixed");
    EXPECT_FLOAT_EQ(mixed->map_base_color.uvScale.x, 4.0F);
    EXPECT_FLOAT_EQ(mixed->map_orm.uvScale.x, 1.0F);
}

} // namespace
