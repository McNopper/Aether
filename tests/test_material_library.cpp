#include <algorithm>
#include <array>
#include <filesystem>
#include <fstream>
#include <gtest/gtest.h>
#include <set>
#include <string>
#include <string_view>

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

} // namespace
