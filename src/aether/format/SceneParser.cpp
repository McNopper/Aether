#include "aether/format/SceneParser.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <optional>
#include <slang-math/slang-math.hpp>
#include <string>
#include <string_view>
#include <toml++/toml.hpp>
#include <unordered_map>
#include <utility>

#include "aether/format/NodeGraph.hpp"
#include "aether/format/SceneAnimator.hpp"
#include "aether/format/toml_readers.hpp"

namespace aether {
namespace {

// ── TOML value readers ─────────────────────────────────────────────────────

/// Read a quaternion stored on disk as [qx, qy, qz, qw] into a slang-math (x,y,z,w) quat.
[[nodiscard]] std::optional<Quat> asQuat(const toml::node& n) {
    const toml::array* arr = n.as_array();
    if (arr == nullptr || arr->size() != 4) {
        return std::nullopt;
    }
    const auto qx = (*arr)[0].value<double>();
    const auto qy = (*arr)[1].value<double>();
    const auto qz = (*arr)[2].value<double>();
    const auto qw = (*arr)[3].value<double>();
    if (!qx || !qy || !qz || !qw) {
        return std::nullopt;
    }
    return Quat{static_cast<float>(*qx), static_cast<float>(*qy), static_cast<float>(*qz), static_cast<float>(*qw)};
}

/// Resolve a `scale` value: a single number (uniform) or a 3-element array.
[[nodiscard]] std::optional<Vec3> asScale(const toml::node& n) {
    if (const auto s = n.value<double>()) {
        const auto scale = static_cast<float>(*s);
        return Vec3{scale, scale, scale};
    }
    return asVec3(n);
}

/// Parse Euler rotation (rotate_x, rotate_y, rotate_z in degrees) from a TOML table.
/// Composed in XYZ order: q = qz * qy * qx. Returns nullopt if no Euler angles present.
[[nodiscard]] std::optional<Quat> parseEulerRotation(const toml::table& tbl) {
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

// ── Section appliers ────────────────────────────────────────────────────────
// Each applies only the keys present in @p tbl, so a referenced base file can be
// applied first and an inline table applied on top to override individual keys.

/// Parse the shared TRS keys (translate, rotate/[Euler], scale) from @p tbl.
/// Used identically by geometry blocks and the camera block — a camera's
/// placement is a plain transform, exactly like a mesh instance's; only the
/// keys actually present in @p tbl are written.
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

/// Resolve a `[section]` that may carry an external `reference` (a base preset
/// file, applied first) plus inline keys that override it. References are
/// resolved relative to the scene file's directory.
void resolveSection(const toml::table& root,
                    std::string_view key,
                    const std::filesystem::path& baseDir,
                    SceneDesc& desc,
                    SectionFn apply) {
    const toml::table* tbl = root[key].as_table();
    if (tbl == nullptr) {
        return;
    }
    if (const auto ref = (*tbl)["reference"].value<std::string>()) {
        try {
            const toml::table ext = toml::parse_file((baseDir / *ref).string());
            apply(ext, desc);
        } catch (const toml::parse_error&) { // NOLINT(bugprone-empty-catch)
            // Missing / malformed reference: fall back to inline keys only.
        }
    }
    apply(*tbl, desc);
}

/// Parse the optional [meta] block: AI context for agents, never affects rendering.
/// Keys that are absent or of the wrong TOML type silently keep their defaults -
/// the block is pure context, so it can never cause a parse error. Reads go
/// through node_view (`operator[]`), which is null-safe for absent keys.
void parseMeta(const toml::table& root, SceneDesc& desc) {
    const toml::table* meta = root["meta"].as_table();
    if (meta == nullptr) {
        return;
    }
    SceneMeta m;
    if (const auto v = (*meta)["schema"].value<std::string>()) {
        m.schema = *v;
    }
    if (const auto v = (*meta)["version"].value<std::int64_t>()) {
        m.version = static_cast<std::uint32_t>(*v);
    }
    if (const auto v = (*meta)["model"].value<std::string>()) {
        m.model = *v;
    }
    if (const auto v = (*meta)["title"].value<std::string>()) {
        m.title = *v;
    }
    if (const auto v = (*meta)["description"].value<std::string>()) {
        m.description = *v;
    }
    if (const auto v = (*meta)["units"].value<std::string>()) {
        m.units = *v;
    }
    if (const auto v = (*meta)["generator"].value<std::string>()) {
        m.generator = *v;
    }
    if (const auto v = (*meta)["assembly"].value<std::string>()) {
        m.assembly = *v;
    }
    desc.meta = std::move(m);
}

/// Parse one link summary table into a `LinkMeta` under @p path. Lenient
/// node_view reads throughout: absent or wrong-typed keys keep their defaults.
void parseLinkTable(const toml::table& linkTbl, const std::string& path, SceneDesc& desc) {
    LinkMeta lm;
    if (const auto v = linkTbl["kind"].value<std::string>()) {
        lm.kind = *v;
    }
    if (const auto v = linkTbl["description"].value<std::string>()) {
        lm.description = *v;
    }
    if (const auto v = linkTbl["triangles"].value<std::int64_t>()) {
        lm.triangles = static_cast<std::uint32_t>(*v);
    }
    if (const auto v = linkTbl["groups"].value<std::int64_t>()) {
        lm.groups = static_cast<std::uint32_t>(*v);
    }
    if (const toml::array* mats = linkTbl["materials"].as_array()) {
        for (auto&& mat : *mats) {
            if (const auto m = mat.value<std::string>()) {
                lm.materials.push_back(*m);
            }
        }
    }
    if (const toml::table* descs = linkTbl["material_descriptions"].as_table()) {
        for (auto&& [matName, node] : *descs) {
            if (const auto d = node.value<std::string>()) {
                lm.materialDescriptions.insert_or_assign(std::string{matName.str()}, *d);
            }
        }
    }
    if (const toml::table* bounds = linkTbl["bounds"].as_table()) {
        const auto mn = bounds->get("min");
        const auto mx = bounds->get("max");
        const auto mnVec = mn ? asVec3(*mn) : std::nullopt;
        const auto mxVec = mx ? asVec3(*mx) : std::nullopt;
        if (mnVec && mxVec) {
            LinkBounds lb{*mnVec, *mxVec};
            if (const auto v = (*bounds)["frame"].value<std::string>()) {
                lb.frame = *v;
            }
            // A wrong-typed or short orientation (e.g. 3 floats) keeps the
            // identity default: meta summaries are lenient, never an error.
            const auto* orient = bounds->get("orientation");
            if (const auto q = orient != nullptr ? asQuat(*orient) : std::nullopt) {
                lb.orientation = *q;
            }
            lm.bounds = std::move(lb);
        }
    }
    desc.links[path] = std::move(lm);
}

/// Parse [meta.link."<path>"] tables: per-linked-file AI summaries. Both
/// authoring shapes land identically: the header form nests the per-path
/// tables under a `link` sub-table of [meta], while an inline quoted key
/// ("link.<path>") sits directly inside [meta].
void parseMetaLinks(const toml::table& root, SceneDesc& desc) {
    const toml::table* meta = root["meta"].as_table();
    if (meta == nullptr) {
        return;
    }
    // Header form: [meta.link."<path>"] — one sub-table per linked file.
    if (const toml::table* linkRoot = (*meta)["link"].as_table()) {
        for (auto&& [key, node] : *linkRoot) {
            if (const toml::table* linkTbl = node.as_table()) {
                parseLinkTable(*linkTbl, std::string{key.str()}, desc);
            }
        }
    }
    // Inline form: "link.<path>" = { ... } keys directly inside [meta].
    for (auto&& [key, node] : *meta) {
        if (!key.str().starts_with("link.")) {
            continue;
        }
        if (const toml::table* linkTbl = node.as_table()) {
            parseLinkTable(*linkTbl, std::string{key.str().substr(5)}, desc);
        }
    }
}

// ── Geometry-block helpers ──────────────────────────────────────────────────
// [[instance]] and [[node]] blocks share their placement and material keys;
// both read them through the helpers below so the semantics stay identical.

/// A fully defaulted TRS placement (identity where a key is absent) — exactly
/// what a flat instance carries.
struct Trs {
    Vec3 translation{0.0F, 0.0F, 0.0F};
    Quat rotation{0.0F, 0.0F, 0.0F, 1.0F}; ///< slang-math order (x, y, z, w)
    Vec3 scale{1.0F, 1.0F, 1.0F};
};

/// Read the shared TRS keys (translate, rotate/[Euler], scale) from @p tbl via
/// parseTRS, defaulting to identity placement.
[[nodiscard]] Trs readTrs(const toml::table& tbl) {
    std::optional<Vec3> translation;
    std::optional<Quat> rotation;
    std::optional<Vec3> scale;
    parseTRS(tbl, translation, rotation, scale);
    return {translation.value_or(Vec3{0.0F, 0.0F, 0.0F}),
            rotation.value_or(Quat{0.0F, 0.0F, 0.0F, 1.0F}),
            scale.value_or(Vec3{1.0F, 1.0F, 1.0F})};
}

/// Read the shared material bindings from @p tbl: a whole-mesh `material`
/// override plus the per-OBJ-group `materials` map.
void readMaterials(const toml::table& tbl,
                   std::string& materialName,
                   std::unordered_map<std::string, std::string>& groupMaterials) {
    if (const toml::table* mats = tbl["materials"].as_table()) {
        for (auto&& [name, mat] : *mats) {
            groupMaterials.insert_or_assign(std::string{name.str()}, mat.value_or<std::string>(""));
        }
    }
    materialName = tbl["material"].value_or<std::string>("");
}

void parseMesh(const toml::table& m, SceneDesc& desc) {
    MeshDesc mesh{};
    mesh.name = m["name"].value_or<std::string>("");
    if (mesh.name.empty()) {
        return; // a mesh must be named so instances can reference it
    }

    const std::string type = m["type"].value_or<std::string>("");
    if (type == "box") {
        mesh.kind = MeshDesc::Kind::Box;
        if (const auto* h = m.get("half_extents")) {
            mesh.boxHalf = asVec3(*h).value_or(Vec3{0.0F, 0.0F, 0.0F});
        }
    } else if (type == "sphere") {
        mesh.kind = MeshDesc::Kind::Sphere;
        mesh.sphereRadius = static_cast<float>(m["radius"].value_or<double>(0.0));
    } else {
        // Default: a Wavefront OBJ. `type` may be omitted (just `path`) or
        // explicitly "object"/"obj".
        mesh.kind = MeshDesc::Kind::Object;
        mesh.objPath = m["path"].value_or<std::string>("");
    }

    // Optional object-space AABB (inline table `bounds = { min=[...], max=[...] }`
    // or a `[mesh.bounds]` sub-table). When absent the renderer derives it.
    if (const toml::table* b = m["bounds"].as_table()) {
        const auto* mn = b->get("min");
        const auto* mx = b->get("max");
        const auto mnVec = mn ? asVec3(*mn) : std::nullopt;
        const auto mxVec = mx ? asVec3(*mx) : std::nullopt;
        if (mnVec && mxVec) {
            mesh.bounds = Aabb{*mnVec, *mxVec};
        }
    }

    // Optional per-group opacity-micromap references: `opacity_micromaps =
    // { "<group>" = "<file>.micromap.toml", ... }` (group name → path, relative
    // to the scene dir). Mirrors the instance `materials` map.
    if (const toml::table* omm = m["opacity_micromaps"].as_table()) {
        for (auto&& [name, path] : *omm) {
            mesh.opacityMicromaps.insert_or_assign(std::string{name.str()}, path.value_or<std::string>(""));
        }
    }

    desc.meshes.push_back(std::move(mesh));
}

void parseInstance(const toml::table& t, SceneDesc& desc) {
    InstanceDesc inst{};
    inst.meshName = t["mesh"].value_or<std::string>("");
    if (inst.meshName.empty()) {
        return; // an instance must reference a declared mesh
    }

    // Material assignment — either a single whole-mesh override or a per-group map.
    readMaterials(t, inst.materialName, inst.groupMaterials);
    inst.matte = t["matte"].value_or<bool>(false);

    // Placement TRS (same shared keys / semantics as the camera block).
    const Trs trs = readTrs(t);
    inst.translation = trs.translation;
    inst.rotation = trs.rotation;
    inst.scale = trs.scale;

    desc.instances.push_back(std::move(inst));
}

/// Parse one [[node]] entry: a named, optionally parented TRS placement with
/// optional mesh + material bindings (all keys exactly the instance ones).
/// An entry without `id` is skipped, like an unnamed mesh — it could never be
/// addressed by a child `parent` ref.
void parseNode(const toml::table& t, SceneDesc& desc) {
    NodeDesc node{};
    node.id = t["id"].value_or<std::string>("");
    if (node.id.empty()) {
        return; // a node must be named so children and resolution can address it
    }
    node.parent = t["parent"].value_or<std::string>(""); // empty = root

    node.meshName = t["mesh"].value_or<std::string>("");
    readMaterials(t, node.materialName, node.groupMaterials);
    node.matte = t["matte"].value_or<bool>(false);

    const Trs trs = readTrs(t);
    node.translation = trs.translation;
    node.rotation = trs.rotation;
    node.scale = trs.scale;

    // META2 - agent-legible hierarchy context (what this node/subtree is).
    // Pure AI context: never affects the resolved flat instance list, so an
    // absent or wrong-typed key just leaves the default.
    node.description = t["description"].value_or<std::string>("");
    if (const toml::array* tags = t["tags"].as_array()) {
        for (auto&& tag : *tags) {
            if (const auto s = tag.value<std::string>()) {
                node.tags.emplace_back(*s);
            }
        }
    }

    desc.nodes.push_back(std::move(node));
}

/// Parse the `[[skin]]` blocks (ANI4) against the completed node graph:
/// `node` + `joints` must name existing nodes (one binding per skinned node),
/// `inverse_bind` is one row-major 16-float matrix per joint (all finite), and
/// the per-vertex `bone_indices` (4 ints inside the joint range) /
/// `bone_weights` (4 finite, non-negative floats) rows must cover the same
/// vertex set. The vertex COUNT is checked against the imported mesh later
/// (validateSkinVertexCounts - the scene loader owns the imports).
bool parseSkins(const toml::table& root, SceneDesc& desc, std::string* error) {
    const toml::array* skins = root["skin"].as_array();
    if (skins == nullptr) {
        return true; // skin-free scenes
    }

    std::unordered_map<std::string, std::size_t> nodeIndex;
    nodeIndex.reserve(desc.nodes.size());
    for (std::size_t i = 0; i < desc.nodes.size(); ++i) {
        nodeIndex.emplace(desc.nodes[i].id, i);
    }

    auto fail = [error](std::string message) {
        if (error != nullptr) {
            *error = std::move(message);
        }
        return false;
    };

    for (auto&& elem : *skins) {
        const toml::table* t = elem.as_table();
        if (t == nullptr) {
            return fail("skin entry must be a table");
        }
        SkinDesc skin;
        skin.nodeId = (*t)["node"].value_or<std::string>("");
        if (skin.nodeId.empty()) {
            return fail("skin entry is missing 'node'");
        }
        if (nodeIndex.find(skin.nodeId) == nodeIndex.end()) {
            return fail("skin references unknown node '" + skin.nodeId + "'");
        }
        for (const SkinDesc& prior : desc.skins) {
            if (prior.nodeId == skin.nodeId) {
                return fail("node '" + skin.nodeId + "' has more than one [[skin]] binding");
            }
        }

        const toml::array* joints = (*t)["joints"].as_array();
        if (joints == nullptr || joints->empty()) {
            return fail("skin '" + skin.nodeId + "' is missing 'joints'");
        }
        for (auto&& j : *joints) {
            const auto s = j.value<std::string>();
            if (!s || s->empty()) {
                return fail("skin '" + skin.nodeId + "' has a non-string or empty joint id");
            }
            if (nodeIndex.find(*s) == nodeIndex.end()) {
                return fail("skin '" + skin.nodeId + "' references unknown joint node '" + *s + "'");
            }
            skin.joints.emplace_back(*s);
        }
        const std::size_t jointCount = skin.joints.size();

        const toml::array* ib = (*t)["inverse_bind"].as_array();
        if (ib == nullptr || ib->size() != jointCount) {
            return fail("skin '" + skin.nodeId + "' needs exactly one inverse_bind matrix (16 floats) per joint");
        }
        for (auto&& m : *ib) {
            const toml::array* row = m.as_array();
            if (row == nullptr || row->size() != 16) {
                return fail("skin '" + skin.nodeId + "' inverse_bind matrix must hold exactly 16 floats");
            }
            for (auto&& v : *row) {
                const auto d = v.value<double>();
                if (!d || !std::isfinite(*d)) {
                    return fail("skin '" + skin.nodeId + "' inverse_bind contains a non-finite value");
                }
                skin.inverseBind.push_back(static_cast<float>(*d));
            }
        }

        const toml::array* bi = (*t)["bone_indices"].as_array();
        if (bi == nullptr || bi->empty()) {
            return fail("skin '" + skin.nodeId + "' is missing 'bone_indices'");
        }
        for (auto&& rowNode : *bi) {
            const toml::array* row = rowNode.as_array();
            if (row == nullptr || row->size() != 4) {
                return fail("skin '" + skin.nodeId + "' bone_indices rows must hold exactly 4 joint indices");
            }
            for (auto&& v : *row) {
                const auto i = v.value<std::int64_t>();
                if (!i || *i < 0 || std::cmp_greater_equal(*i, jointCount)) {
                    return fail("skin '" + skin.nodeId +
                                "' bone_indices entry is not an integer joint index inside [0, joints)");
                }
                skin.boneIndices.push_back(static_cast<std::uint32_t>(*i));
            }
        }

        const toml::array* bw = (*t)["bone_weights"].as_array();
        if (bw == nullptr || bw->size() != bi->size()) {
            return fail("skin '" + skin.nodeId + "' needs bone_weights with the same row count as bone_indices");
        }
        for (auto&& rowNode : *bw) {
            const toml::array* row = rowNode.as_array();
            if (row == nullptr || row->size() != 4) {
                return fail("skin '" + skin.nodeId + "' bone_weights rows must hold exactly 4 weights");
            }
            for (auto&& v : *row) {
                const auto d = v.value<double>();
                if (!d || !std::isfinite(*d) || *d < 0.0) {
                    return fail("skin '" + skin.nodeId + "' bone_weights must be finite and >= 0");
                }
                skin.boneWeights.push_back(static_cast<float>(*d));
            }
        }

        // ANI4-DQS blend mode (optional): "lbs" (default) | "dqs".
        if (const auto blend = (*t)["blend"].value<std::string>()) {
            if (*blend == "lbs") {
                skin.blend = SkinDesc::Blend::Lbs;
            } else if (*blend == "dqs") {
                skin.blend = SkinDesc::Blend::Dqs;
            } else {
                return fail("skin '" + skin.nodeId + "': unknown blend '" + *blend + "' (lbs | dqs)");
            }
        }

        desc.skins.push_back(std::move(skin));
    }
    return true;
}

// ── Lights ──────────────────────────────────────────────────────────────────

[[nodiscard]] bool isFinite(const Vec3& v) {
    return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z);
}

[[nodiscard]] bool isFinite(const Quat& q) {
    return std::isfinite(q.x) && std::isfinite(q.y) && std::isfinite(q.z) && std::isfinite(q.w);
}

/// Parse the `[[light]]` array into `desc.lights`. Every value is validated: a
/// light that could not be rendered as authored is a parse error naming it,
/// never a silently defaulted entry. The shared keys are `type`, `name`, the
/// camera block's placement keys (`translate`, `rotate` or `rotate_x/y/z`; a
/// light has no scale), `color`, `color_space`, `intensity` and `unit`; each
/// type accepts only its own additional keys.
bool parseLights(const toml::table& root, SceneDesc& desc, std::string* error) {
    const toml::array* lights = root["light"].as_array();
    if (lights == nullptr) {
        return true; // light-free scenes
    }

    auto fail = [error](std::string message) {
        if (error != nullptr) {
            *error = std::move(message);
        }
        return false;
    };

    static const std::unordered_map<std::string, LightDesc::Type> kTypes{
        {"point", LightDesc::Type::Point},
        {"spot", LightDesc::Type::Spot},
        {"rect", LightDesc::Type::Rect},
        {"directional", LightDesc::Type::Directional},
    };
    static const std::unordered_map<std::string, LightDesc::Unit> kUnits{
        {"candela", LightDesc::Unit::Candela},
        {"lumen", LightDesc::Unit::Lumen},
        {"nit", LightDesc::Unit::Nit},
        {"lux", LightDesc::Unit::Lux},
    };

    for (auto&& elem : *lights) {
        const toml::table* t = elem.as_table();
        if (t == nullptr) {
            return fail("light entry must be a table");
        }
        // Messages name the light by its `name`, or by its position when the
        // name itself is what is wrong.
        const std::string name = (*t)["name"].value_or<std::string>("");
        const auto label = [&]() {
            return name.empty() ? "light entry " + std::to_string(desc.lights.size() + 1) : "light '" + name + "'";
        };

        const std::string typeToken = (*t)["type"].value_or<std::string>("");
        const auto typeIt = kTypes.find(typeToken);
        if (typeIt == kTypes.end()) {
            return fail(label() + ": unknown type '" + typeToken + "' (point | spot | rect | directional)");
        }
        const LightDesc::Type type = typeIt->second;
        const bool punctual = type == LightDesc::Type::Point || type == LightDesc::Type::Spot;

        if (name.empty()) {
            return fail("light entry of type '" + typeToken + "' is missing 'name'");
        }
        for (const LightDesc& prior : desc.lights) {
            if (prior.name == name) {
                return fail(label() + ": the name is used by more than one light");
            }
        }

        LightDesc light;
        light.type = type;
        light.name = name;

        // Placement: the camera block's TRS vocabulary without scale.
        if (const auto* tr = t->get("translate")) {
            const auto p = asVec3(*tr);
            if (!p || !isFinite(*p)) {
                return fail(label() + ": translate must hold 3 finite numbers");
            }
            light.translation = *p;
        }
        if (t->contains("scale")) {
            return fail(label() + ": a light has no scale (a rect light is sized by half_extents)");
        }
        if (const auto* r = t->get("rotate")) {
            const auto q = asQuat(*r);
            // A zero quaternion is not a rotation; anything else is normalized.
            const float norm = q ? std::sqrt(q->x * q->x + q->y * q->y + q->z * q->z + q->w * q->w) : 0.0F;
            if (!q || !isFinite(*q) || !(norm > 0.0F) || !std::isfinite(norm)) {
                return fail(label() + ": rotate must hold 4 finite numbers [qx, qy, qz, qw] forming a rotation");
            }
            light.rotation = sm::normalize(*q);
        } else if (t->contains("rotate_x") || t->contains("rotate_y") || t->contains("rotate_z")) {
            for (const char* key : {"rotate_x", "rotate_y", "rotate_z"}) {
                if (const auto* n = t->get(key); n != nullptr) {
                    const auto v = n->value<double>();
                    if (!v || !std::isfinite(*v)) {
                        return fail(label() + ": " + key + " must be a finite number (degrees)");
                    }
                }
            }
            light.rotation = *parseEulerRotation(*t);
        }

        // Emission: color * intensity, in the unit that fits the type.
        if (const auto* c = t->get("color")) {
            const auto v = asVec3(*c);
            if (!v || !isFinite(*v) || v->x < 0.0F || v->y < 0.0F || v->z < 0.0F) {
                return fail(label() + ": color must hold 3 finite numbers, each at least 0");
            }
            light.color = *v;
        }
        if (const auto* cs = t->get("color_space")) {
            const auto token = cs->value<std::string>();
            if (!token ||
                (*token != "lin_rec709_scene" && *token != "lin_rec2020_scene" && *token != "lin_ap1_scene")) {
                return fail(label() + ": unknown color_space (lin_rec709_scene | lin_rec2020_scene | lin_ap1_scene)");
            }
            light.colorSpace = *token;
        }
        const auto* intensity = t->get("intensity");
        if (intensity == nullptr) {
            return fail(label() + " is missing 'intensity'");
        }
        const auto intensityValue = intensity->value<double>();
        if (!intensityValue || !std::isfinite(*intensityValue) || *intensityValue <= 0.0) {
            return fail(label() + ": intensity must be a finite number above 0");
        }
        light.intensity = static_cast<float>(*intensityValue);

        const std::string unitToken = (*t)["unit"].value_or<std::string>("");
        const auto unitIt = kUnits.find(unitToken);
        if (unitIt == kUnits.end()) {
            return fail(t->contains("unit")
                            ? label() + ": unknown unit '" + unitToken + "' (candela | lumen | nit | lux)"
                            : label() + " is missing 'unit'");
        }
        light.unit = unitIt->second;
        const bool unitFitsType = punctual
                                      ? (light.unit == LightDesc::Unit::Candela || light.unit == LightDesc::Unit::Lumen)
                                      : (type == LightDesc::Type::Rect ? light.unit == LightDesc::Unit::Nit
                                                                       : light.unit == LightDesc::Unit::Lux);
        if (!unitFitsType) {
            const char* expected = punctual ? "candela | lumen" : (type == LightDesc::Type::Rect ? "nit" : "lux");
            std::string message = label();
            message += ": unit '";
            message += unitToken;
            message += "' does not fit type '";
            message += typeToken;
            message += "' (";
            message += expected;
            message += ")";
            return fail(std::move(message));
        }

        // Type-specific keys.
        if (const auto* n = t->get("range")) {
            const auto v = n->value<double>();
            if (!punctual) {
                return fail(label() + ": range is a point or spot key");
            }
            if (!v || !std::isfinite(*v) || *v < 0.0) {
                return fail(label() + ": range must be a finite number, at least 0 (0 = no cutoff)");
            }
            light.range = static_cast<float>(*v);
        }
        if (const auto* h = t->get("half_extents")) {
            if (type != LightDesc::Type::Rect) {
                return fail(label() + ": half_extents is a rect key");
            }
            const toml::array* arr = h->as_array();
            const bool two = arr != nullptr && arr->size() == 2;
            const auto w = two ? (*arr)[0].value<double>() : std::nullopt;
            const auto v = two ? (*arr)[1].value<double>() : std::nullopt;
            if (!w || !v || !std::isfinite(*w) || !std::isfinite(*v) || *w <= 0.0 || *v <= 0.0) {
                return fail(label() + ": half_extents must hold 2 finite numbers, each above 0");
            }
            light.halfWidth = static_cast<float>(*w);
            light.halfHeight = static_cast<float>(*v);
        }
        if (type == LightDesc::Type::Rect && !t->contains("half_extents")) {
            return fail(label() + " is missing 'half_extents'");
        }
        struct Angle {
            const char* key;
            float LightDesc::* member;
        };
        for (const Angle& angle :
             {Angle{"inner_angle", &LightDesc::innerAngle}, Angle{"outer_angle", &LightDesc::outerAngle}}) {
            const auto* n = t->get(angle.key);
            if (n == nullptr) {
                if (type == LightDesc::Type::Spot) {
                    return fail(label() + " is missing '" + angle.key + "'");
                }
                continue;
            }
            if (type != LightDesc::Type::Spot) {
                return fail(label() + ": " + angle.key + " is a spot key");
            }
            const auto v = n->value<double>();
            if (!v || !std::isfinite(*v) || *v < 0.0 || *v > 90.0) {
                return fail(label() + ": " + angle.key + " must be a finite half angle in degrees inside [0, 90]");
            }
            light.*angle.member = static_cast<float>(*v);
        }
        if (type == LightDesc::Type::Spot) {
            if (light.outerAngle <= 0.0F) {
                return fail(label() + ": outer_angle must be above 0");
            }
            if (light.innerAngle > light.outerAngle) {
                return fail(label() + ": inner_angle must not exceed outer_angle");
            }
        }

        desc.lights.push_back(std::move(light));
    }
    return true;
}

} // namespace

std::optional<SceneDesc> SceneParser::parse(const std::filesystem::path& sceneFile) {
    return parse(sceneFile, nullptr);
}

std::optional<SceneDesc> SceneParser::parse(const std::filesystem::path& sceneFile, std::string* errorMessage) {
    toml::table root;
    try {
        root = toml::parse_file(sceneFile.string());
    } catch (const toml::parse_error& e) {
        // Surface the real syntax error (file + line) to the validation CLI /
        // agent loop instead of a bare "malformed" shrug.
        if (errorMessage) {
            *errorMessage = "TOML syntax error: " + std::string(e.description());
        }
        return std::nullopt;
    }

    SceneDesc desc{};
    const std::filesystem::path baseDir = sceneFile.parent_path();

    // ── Material libraries: `material_libraries` (string or array of strings) ──
    if (const auto* node = root.get("material_libraries")) {
        if (const auto single = node->value<std::string>()) {
            desc.mtllibs.emplace_back(*single);
        } else if (const toml::array* arr = node->as_array()) {
            for (const auto& elem : *arr) {
                if (const auto s = elem.value<std::string>()) {
                    desc.mtllibs.emplace_back(*s);
                }
            }
        }
    }

    // ── Settings sections (each supports `reference` + inline override) ──
    resolveSection(root, "render", baseDir, desc, applyRender);
    resolveSection(root, "camera", baseDir, desc, applyCamera);
    resolveSection(root, "tonemap", baseDir, desc, applyTonemap);
    resolveSection(root, "post_tonemap", baseDir, desc, applyPostTonemap);
    resolveSection(root, "haze", baseDir, desc, applyHaze);
    if (!validateHaze(desc, errorMessage) || !validateEnvironmentRotation(desc, errorMessage)) {
        return std::nullopt;
    }

    // ── Agent metadata ([meta] / [meta.link]) — pure AI context ─────────────
    // Parsed exactly once per scene, independent of [[mesh]] presence: the
    // calls used to sit inside the mesh loop below, so a mesh-less scene
    // silently dropped its meta block entirely.
    parseMeta(root, desc);
    parseMetaLinks(root, desc);

    // ── Meshes (unique declarations) + instances (placements) ──
    if (const toml::array* meshes = root["mesh"].as_array()) {
        for (const auto& elem : *meshes) {
            if (const toml::table* m = elem.as_table()) {
                parseMesh(*m, desc);
            }
        }
    }
    if (const toml::array* instances = root["instance"].as_array()) {
        for (const auto& elem : *instances) {
            if (const toml::table* t = elem.as_table()) {
                parseInstance(*t, desc);
            }
        }
    }

    if (desc.camera.lensRadius && (!std::isfinite(*desc.camera.lensRadius) || *desc.camera.lensRadius < 0.0F)) {
        if (errorMessage != nullptr) {
            *errorMessage = "camera lens_radius must be finite and non-negative";
        }
        return std::nullopt;
    }
    if (desc.camera.focusDistance &&
        (!std::isfinite(*desc.camera.focusDistance) || *desc.camera.focusDistance <= 0.0F)) {
        if (errorMessage != nullptr) {
            *errorMessage = "camera focus_distance must be finite and positive";
        }
        return std::nullopt;
    }

    // ── Node graph (optional; resolves into the flat instance list) ──
    if (const toml::array* nodes = root["node"].as_array()) {
        for (const auto& elem : *nodes) {
            if (const toml::table* t = elem.as_table()) {
                parseNode(*t, desc);
            }
        }
        if (!resolveNodes(desc, errorMessage)) {
            return std::nullopt;
        }
    }

    // Camera-from-node (ANI8): `[camera] node = "<id>"` binds against the
    // completed node graph (the settings sections parse before [[node]], so
    // the existence check has to run here, next to the other graph bindings).
    if (desc.camera.nodeId) {
        const std::string& want = *desc.camera.nodeId;
        const auto it = std::find_if(
            desc.nodes.begin(), desc.nodes.end(), [&want](const NodeDesc& node) { return node.id == want; });
        if (it == desc.nodes.end()) {
            if (errorMessage != nullptr) {
                *errorMessage = "camera references unknown node '" + want + "'";
            }
            return std::nullopt;
        }
    }

    // Skins (optional; ANI4 - bind against the completed node graph).
    if (!parseSkins(root, desc, errorMessage)) {
        return std::nullopt;
    }

    // Morph targets (optional; ANI5 - bind against the mesh list; must run
    // BEFORE parseAnimations, whose morph-weight tracks bind against them).
    if (!parseMorphs(root, desc, errorMessage)) {
        return std::nullopt;
    }

    // ── Animations (optional; bind against the completed node graph) ──
    if (!parseAnimations(root, desc, errorMessage)) {
        return std::nullopt;
    }

    // ── Lights (optional; world-space analytic emitters) ──
    if (!parseLights(root, desc, errorMessage)) {
        return std::nullopt;
    }

    return desc;
}

} // namespace aether
