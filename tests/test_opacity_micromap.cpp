// Opacity-micromap asset tests: the `.micromap.toml` + `.omm` pair parsed by
// OmmImporter, the material's `map_geometry_opacity` input, and the mesh-level
// `opacity_micromaps` reference that binds a baked micromap to an OBJ group.
//
// The micromap is only ever an ACCELERATOR for OpenPBR `geometry_opacity`, so
// these tests pin the structural contract a consumer relies on: one index per
// base triangle, record ordinals resolving into `triangles`, specials preserved
// as negative values, and the usage histogram agreeing with the record count.

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <gtest/gtest.h>
#include <string>

#include "aether/format/MaterialLibrary.hpp"
#include "aether/format/ObjImporter.hpp"
#include "aether/format/OmmImporter.hpp"
#include "aether/format/SceneParser.hpp"
#include "aether/types/OpacityMicromap.hpp"

namespace {

std::filesystem::path assetsDir() {
    return std::filesystem::path{AETHER_ASSETS_DIR};
}

/// Write @p text to a temp file and return its path (removed by the caller).
std::filesystem::path writeTemp(const std::string& name, const std::string& text) {
    const std::filesystem::path path = std::filesystem::temp_directory_path() / name;
    std::ofstream out(path, std::ios::binary);
    out << text;
    return path;
}

} // namespace

TEST(OmmImporter, ParsesShippedShaderballCheckerAsset) {
    const auto data = aether::OmmImporter::parse(assetsDir() / "shaderball_checker_omm.micromap.toml");
    ASSERT_TRUE(data.has_value());
    ASSERT_FALSE(data->groups.empty());

    for (const aether::OpacityMicromapGroup& g : data->groups) {
        // One micromap index per base triangle — this is what the BLAS build
        // asserts against its primitive count.
        EXPECT_EQ(g.micromapIndices.size(), g.triangleCount) << "group " << g.name;

        std::uint32_t records = 0;
        for (const std::int32_t idx : g.micromapIndices) {
            if (idx < 0) {
                // Specials are the four Vulkan reserved values.
                EXPECT_GE(idx, -4) << "group " << g.name;
                continue;
            }
            EXPECT_LT(static_cast<std::size_t>(idx), g.triangles.size()) << "group " << g.name;
            ++records;
        }
        EXPECT_EQ(records, g.triangles.size()) << "group " << g.name;

        // Every record's data offset must address the packed-state buffer.
        for (const aether::OpacityMicromapTriangle& t : g.triangles) {
            EXPECT_LT(t.dataOffset, g.dataBits.size()) << "group " << g.name;
            EXPECT_TRUE(t.format == 1 || t.format == 2) << "group " << g.name;
        }

        // The usage histogram is build input for vkGetMicromapBuildSizesEXT; its
        // total must equal the number of records it describes.
        std::uint32_t declared = 0;
        for (const aether::OpacityMicromapUsage& u : g.usage) {
            declared += u.count;
        }
        EXPECT_EQ(declared, g.triangles.size()) << "group " << g.name;
    }
}

TEST(OmmImporter, RejectsMissingAndMalformedAssets) {
    EXPECT_FALSE(aether::OmmImporter::parse(assetsDir() / "does_not_exist.micromap.toml").has_value());

    // Descriptor naming a group the sidecar does not contain.
    const auto omm = writeTemp("aether_omm_test.omm", "G Present\nS -2\n");
    const auto toml = writeTemp("aether_omm_test.micromap.toml",
                                "[data]\nfile = \"aether_omm_test.omm\"\n\n"
                                "[[group]]\nname = \"Absent\"\ntriangle_count = 1\nusage = []\n");
    EXPECT_FALSE(aether::OmmImporter::parse(toml).has_value());

    // Record count drifting from the declared triangle_count.
    const auto toml2 = writeTemp("aether_omm_test2.micromap.toml",
                                 "[data]\nfile = \"aether_omm_test.omm\"\n\n"
                                 "[[group]]\nname = \"Present\"\ntriangle_count = 7\nusage = []\n");
    EXPECT_FALSE(aether::OmmImporter::parse(toml2).has_value());

    std::filesystem::remove(omm);
    std::filesystem::remove(toml);
    std::filesystem::remove(toml2);
}

TEST(MaterialLibrary, ParsesMapOpacity) {
    aether::MaterialLibrary lib;
    ASSERT_TRUE(lib.load(assetsDir() / "shaderball_checker.materials.toml"));

    const auto hero = lib.get("CheckerBall");
    ASSERT_TRUE(hero.has_value());
    EXPECT_EQ(hero->map_geometry_opacity.path, "checker_opacity.png");
    EXPECT_EQ(hero->map_geometry_opacity.colorSpace, aether::TextureColorSpace::Data);
    EXPECT_FLOAT_EQ(hero->geometry_opacity, 1.0F);

    // A material without the map leaves the slot empty — that is the signal the
    // loader uses to decide a mesh needs no cutout handling at all.
    const auto neutral = lib.get("NeutralBall");
    ASSERT_TRUE(neutral.has_value());
    EXPECT_TRUE(neutral->map_geometry_opacity.empty());
}

TEST(SceneParser, ParsesOpacityMicromapReferences) {
    const auto scene = aether::SceneParser::parse(assetsDir() / "shaderball_checker.scene.toml");
    ASSERT_TRUE(scene.has_value());

    const aether::MeshDesc* plain = nullptr;
    const aether::MeshDesc* accelerated = nullptr;
    for (const aether::MeshDesc& m : scene->meshes) {
        if (m.name == "shader_ball_plain") {
            plain = &m;
        } else if (m.name == "shader_ball_omm") {
            accelerated = &m;
        }
    }
    ASSERT_NE(plain, nullptr);
    ASSERT_NE(accelerated, nullptr);

    // The two meshes are the same OBJ; only one declares the acceleration.
    EXPECT_EQ(plain->objPath, accelerated->objPath);
    EXPECT_TRUE(plain->opacityMicromaps.empty());
    EXPECT_EQ(accelerated->opacityMicromaps.size(), 2U);
    for (const auto& [group, file] : accelerated->opacityMicromaps) {
        EXPECT_TRUE(group == "BallSurface" || group == "BaseFoot");
        EXPECT_EQ(file, "shaderball_checker_omm.micromap.toml");
    }
}

TEST(OmmImporter, BlenderExporterGoldenDescriptorBindsOnlyItsGGroup) {
    // Golden text emitted verbatim by blender_to_aether's bake helper
    // (render_micromap_toml(..., rel_base=scene_dir) + render_omm). Pins both C++
    // importers and SceneParser to the exporter's exact bytes and to Harmonia's
    // lookup rule (`g.name` key present as a `[[group]]` name in that file).
    namespace fs = std::filesystem;
    const fs::path dir = fs::temp_directory_path() / "aether_omm_blender_golden_test";
    std::error_code ec;
    fs::remove_all(dir, ec);
    fs::create_directories(dir, ec);

    const std::string objText = "o Mixed\n"
                                "g Mixed_Cut\nusemtl Cut\n"
                                "v 0 0 0\nv 1 0 0\nv 1 1 0\nvt 0 0\nvt 1 0\nvt 1 1\nf 1/1 2/2 3/3\n"
                                "g Mixed_Plain\nusemtl Plain\n"
                                "v 0 0 1\nv 1 0 1\nv 1 1 1\nvt 0 0\nvt 1 0\nvt 1 1\nf 4/4 5/5 6/6\n";
    {
        std::ofstream out(dir / "Mixed.obj", std::ios::binary);
        out << objText;
    }
    {
        std::ofstream out(dir / "Mixed_omm.omm", std::ios::binary);
        out << "# Mixed.obj opacity micromap text source (omm-text/v1)\n"
               "# Source texture: cut.png\n\n"
               "G Mixed_Cut\n"
               "# 1 triangles, material=Cut, level=2, format=2, geometry_opacity=1\n"
               "S -4\n";
    }
    const fs::path tomlPath = dir / "Mixed_omm.micromap.toml";
    {
        std::ofstream out(tomlPath, std::ios::binary);
        out << "# opacity micromap descriptor (Aether omm-text/v1).\n"
               "format = \"omm-text/v1\"\n"
               "source_obj = \"Mixed.obj\"\n"
               "source_scene = \"scene.scene.toml\"\n"
               "source_material_library = \"lib.materials.toml\"\n"
               "source_texture = \"textures/cut.png\"\n"
               "default_subdivision_level = 2\n"
               "default_format = 2\n\n"
               "[data]\n"
               "file = \"Mixed_omm.omm\"\n\n"
               "[[group]]\n"
               "name = \"Mixed_Cut\"\n"
               "source_material = \"Cut\"\n"
               "triangle_count = 1  # base triangles (T + S)\n"
               "record_count = 0  # T records (special = 1)\n"
               "usage = []\n";
    }

    const auto groups = aether::ObjImporter::parse(dir / "Mixed.obj");
    ASSERT_TRUE(groups.has_value());
    ASSERT_EQ(groups->size(), 2U);
    EXPECT_EQ((*groups)[0].name, "Mixed_Cut");
    EXPECT_EQ((*groups)[0].materialName, "Cut");
    EXPECT_EQ((*groups)[1].name, "Mixed_Plain");
    EXPECT_EQ((*groups)[1].materialName, "Plain");

    const auto ommData = aether::OmmImporter::parse(tomlPath);
    ASSERT_TRUE(ommData.has_value());
    ASSERT_EQ(ommData->groups.size(), 1U);
    EXPECT_EQ(ommData->groups[0].name, "Mixed_Cut");
    EXPECT_EQ(ommData->groups[0].triangleCount, 1U);
    EXPECT_EQ(ommData->groups[0].micromapIndices.size(), 1U);
    EXPECT_EQ(ommData->groups[0].micromapIndices[0], -4) << "special -4 preserved";

    // SceneParser stores opacity_micromaps on MeshDesc keyed by the group label.
    const fs::path scenePath = writeTemp("aether_omm_blender_scene.toml",
                                         "[[mesh]]\n"
                                         "name = \"Mixed\"\n"
                                         "path = \"Mixed.obj\"\n"
                                         "opacity_micromaps = { \"Mixed_Cut\" = \"Mixed_omm.micromap.toml\" }\n");
    const auto scene = aether::SceneParser::parse(scenePath);
    ASSERT_TRUE(scene.has_value());
    ASSERT_EQ(scene->meshes.size(), 1U);
    ASSERT_EQ(scene->meshes[0].opacityMicromaps.count("Mixed_Cut"), 1U);
    EXPECT_EQ(scene->meshes[0].opacityMicromaps.at("Mixed_Cut"), "Mixed_omm.micromap.toml");

    std::filesystem::remove(scenePath, ec);
    fs::remove_all(dir, ec);
}
