#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <gtest/gtest.h>
#include <string>
#include <vector>

#include "aether/format/ObjImporter.hpp"

namespace {

std::filesystem::path assetsDir() {
    return std::filesystem::path{AETHER_ASSETS_DIR};
}

// An OBJ written for one test and removed again, so a test can pin a parsing rule without a
// committed asset.
class TemporaryObj {
  public:
    explicit TemporaryObj(const std::string& text) {
        m_path = std::filesystem::temp_directory_path() / "aether_obj_importer_test.obj";
        std::ofstream stream{m_path, std::ios::binary | std::ios::trunc};
        stream << text;
    }
    ~TemporaryObj() {
        std::error_code error;
        std::filesystem::remove(m_path, error);
    }
    TemporaryObj(const TemporaryObj&) = delete;
    TemporaryObj& operator=(const TemporaryObj&) = delete;
    [[nodiscard]] const std::filesystem::path& path() const noexcept { return m_path; }

  private:
    std::filesystem::path m_path;
};

TEST(ObjImporter, ParsesCornellBox) {
    const auto groups = aether::ObjImporter::parse(assetsDir() / "cornell.obj");
    ASSERT_TRUE(groups.has_value());
    EXPECT_FALSE(groups->empty());
}

TEST(ObjImporter, GroupsHaveValidIndexedGeometry) {
    const auto groups = aether::ObjImporter::parse(assetsDir() / "cornell.obj");
    ASSERT_TRUE(groups.has_value());

    bool anyGeometry = false;
    for (const auto& group : *groups) {
        // Every emitted index must reference a valid deduplicated vertex.
        for (const std::uint32_t idx : group.mesh.indices) {
            ASSERT_LT(idx, group.mesh.vertices.size());
        }
        // Indices describe triangles.
        EXPECT_EQ(group.mesh.indices.size() % 3U, 0U);
        if (!group.mesh.empty()) {
            anyGeometry = true;
        }
    }
    EXPECT_TRUE(anyGeometry);
}

TEST(ObjImporter, NamedGroupsArePreserved) {
    const auto groups = aether::ObjImporter::parse(assetsDir() / "cornell.obj");
    ASSERT_TRUE(groups.has_value());

    // The Cornell box OBJ splits into named groups (Floor, Ceiling, walls, …).
    EXPECT_GT(groups->size(), 1U);
    for (const auto& group : *groups) {
        EXPECT_FALSE(group.name.empty());
    }
}

TEST(ObjImporter, UsemtlSplitsAreAddressableByTheirMaterialName) {
    // The committed Blender multi-material export: one `o` line, then one
    // `usemtl` per material slot. The split is only assignable if each sub-mesh
    // carries the label that distinguishes it from its siblings.
    const auto groups = aether::ObjImporter::parse(assetsDir() / "FeatureCube.obj");
    ASSERT_TRUE(groups.has_value());
    ASSERT_EQ(groups->size(), 2U);

    std::vector<std::string> materialNames;
    for (const auto& group : *groups) {
        // The object name is shared by both sub-meshes - it cannot tell them apart.
        EXPECT_EQ(group.name, "FeatureCube");
        EXPECT_EQ(group.mesh.indices.size(), 18U) << "six triangles per slot";
        materialNames.push_back(group.materialName);
    }
    ASSERT_EQ(materialNames.size(), 2U);
    EXPECT_EQ(materialNames[0], "MatAlpha");
    EXPECT_EQ(materialNames[1], "MatBeta");
}

TEST(ObjImporter, SubmeshsWithoutUsemtlCarryNoMaterialName) {
    // A hand-authored OBJ groups by `g`/`o` only - nothing to carry.
    const auto groups = aether::ObjImporter::parse(assetsDir() / "cornell.obj");
    ASSERT_TRUE(groups.has_value());
    ASSERT_GT(groups->size(), 1U);
    for (const auto& group : *groups) {
        EXPECT_TRUE(group.materialName.empty());
    }
}

TEST(ObjImporter, MissingFileReturnsNullopt) {
    const auto groups = aether::ObjImporter::parse(assetsDir() / "no_such_mesh.obj");
    EXPECT_FALSE(groups.has_value());
}

// A corner without a `vn`, or with a degenerate (zero-length) one, takes the area-weighted
// geometric normal of its position; every other authored normal is kept. usd_to_aether applies
// the same rule to USD meshes.
TEST(ObjImporter, CornerWithoutUsableNormalTakesTheGeometricNormal) {
    const TemporaryObj obj("o quad\n"
                           "v 0 0 0\n"
                           "v 1 0 0\n"
                           "v 1 1 0\n"
                           "v 0 1 0\n"
                           "vn 0 0.6 0.8\n"
                           "vn 0 0 0\n"
                           "f 1//1 2//2 3//1\n"
                           "f 1//1 3//1 4//1\n");
    const auto groups = aether::ObjImporter::parse(obj.path());
    ASSERT_TRUE(groups.has_value());
    ASSERT_EQ(groups->size(), 1U);
    const auto& vertices = groups->front().mesh.vertices;
    ASSERT_EQ(vertices.size(), 4U); // one vertex per position: each position keeps one normal

    const auto hasNormal = [](const aether::Vertex& vertex, float x, float y, float z) {
        return std::abs(vertex.normal.x - x) < 1.0e-5F && std::abs(vertex.normal.y - y) < 1.0e-5F &&
               std::abs(vertex.normal.z - z) < 1.0e-5F;
    };
    // Three positions use the authored `vn 0 0.6 0.8`; the position whose only corner names the
    // degenerate normal gets the geometric normal (0, 0, 1) of its triangle.
    int authored = 0;
    int geometric = 0;
    for (const auto& vertex : vertices) {
        if (hasNormal(vertex, 0.0F, 0.6F, 0.8F)) {
            ++authored;
        } else if (hasNormal(vertex, 0.0F, 0.0F, 1.0F)) {
            ++geometric;
        }
    }
    EXPECT_EQ(authored, 3);
    EXPECT_EQ(geometric, 1);
}

TEST(ObjImporter, BlenderMaterialGroupLabelsAreSubmeshNames) {
    // Exact line layout Blender's wm.obj_export writes with export_material_groups=True:
    // `g` precedes `usemtl`, and `g <obj>_<mat>` is what Harmonia's opacity_micromaps keys
    // address (`ommForGroup[g.name]`), while node `materials` bindings use `usemtl`.
    TemporaryObj multi{"o Cube\n"
                       "g Cube_Cutout\n"
                       "usemtl Cutout\n"
                       "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\n"
                       "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\n"
                       "f 1/1 2/2 3/3\nf 1/1 3/3 4/4\n"
                       "g Cube_Plain\n"
                       "usemtl Plain\n"
                       "v 0 0 1\nv 1 0 1\nv 1 1 1\nv 0 1 1\n"
                       "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\n"
                       "f 5/5 6/6 7/7\nf 5/5 7/7 8/8\n"};
    const auto multiGroups = aether::ObjImporter::parse(multi.path());
    ASSERT_TRUE(multiGroups.has_value());
    ASSERT_EQ(multiGroups->size(), 2U);
    EXPECT_EQ((*multiGroups)[0].name, "Cube_Cutout");
    EXPECT_EQ((*multiGroups)[0].materialName, "Cutout");
    EXPECT_EQ((*multiGroups)[1].name, "Cube_Plain");
    EXPECT_EQ((*multiGroups)[1].materialName, "Plain");
    EXPECT_EQ((*multiGroups)[0].mesh.indices.size(), 6U);
    EXPECT_EQ((*multiGroups)[1].mesh.indices.size(), 6U);

    // Single-slot OBJ with export_materials=False still carries `g` and no `usemtl`:
    // name is the `g` label and materialName is empty (whole-node material applies).
    TemporaryObj single{"o Cube\n"
                        "g Cube_Cutout\n"
                        "v 0 0 0\nv 1 0 0\nv 1 1 0\n"
                        "f 1 2 3\n"};
    const auto singleGroups = aether::ObjImporter::parse(single.path());
    ASSERT_TRUE(singleGroups.has_value());
    ASSERT_EQ(singleGroups->size(), 1U);
    EXPECT_EQ((*singleGroups)[0].name, "Cube_Cutout");
    EXPECT_TRUE((*singleGroups)[0].materialName.empty());
}

} // namespace
