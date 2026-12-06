#include "aether/format/ObjImporter.hpp"

#include <charconv>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <system_error>
#include <unordered_map>
#include <utility>

namespace aether {
namespace {

struct ObjIndex {
    std::int32_t m_position = 0;
    std::int32_t m_texcoord = 0;
    std::int32_t m_normal = 0;
};

struct PendingMesh {
    std::string m_name;
    std::vector<ObjIndex> m_indices;
};

// ── Vertex deduplication ──────────────────────────────────────────────────
// aether::Vertex is 8 tightly-packed floats (position, normal, uv) with no
// padding, so byte-wise hashing/comparison is well-defined.

struct VertexHash {
    [[nodiscard]] std::size_t operator()(const Vertex& v) const noexcept {
        const auto* bytes = reinterpret_cast<const unsigned char*>(&v);
        std::uint64_t hash = 1469598103934665603ULL; // FNV-1a offset basis
        for (std::size_t i = 0; i < sizeof(Vertex); ++i) {
            hash ^= bytes[i];
            hash *= 1099511628211ULL; // FNV-1a prime
        }
        return static_cast<std::size_t>(hash);
    }
};

struct VertexEqual {
    [[nodiscard]] bool operator()(const Vertex& a, const Vertex& b) const noexcept {
        // Safe: MeshData.hpp static_asserts that Vertex is 8 tightly packed floats (no padding).
        // NOLINTNEXTLINE(bugprone-suspicious-memory-comparison)
        return std::memcmp(&a, &b, sizeof(Vertex)) == 0;
    }
};

// ── Text helpers ─────────────────────────────────────────────────────────

[[nodiscard]] std::string trim(std::string_view sv) {
    const auto first = sv.find_first_not_of(" \t\r\n");
    if (first == std::string_view::npos) {
        return {};
    }
    return std::string(sv.substr(first, sv.find_last_not_of(" \t\r\n") - first + 1));
}

[[nodiscard]] bool parseVec3(std::istringstream& s, Vec3& v) {
    return static_cast<bool>(s >> v.x >> v.y >> v.z);
}

[[nodiscard]] bool parseVec2(std::istringstream& s, Vec2& v) {
    return static_cast<bool>(s >> v.x >> v.y);
}

[[nodiscard]] std::int32_t resolveIndex(std::int32_t idx, std::size_t count) noexcept {
    if (idx > 0) {
        return idx - 1;
    }
    if (idx < 0) {
        return static_cast<std::int32_t>(count) + idx;
    }
    return -1;
}

[[nodiscard]] std::optional<std::int32_t> parseInt(std::string_view sv) noexcept {
    std::int32_t value = 0;
    const auto res = std::from_chars(sv.data(), sv.data() + sv.size(), value);
    if (res.ec != std::errc{} || res.ptr != sv.data() + sv.size()) {
        return std::nullopt;
    }
    return value;
}

[[nodiscard]] std::optional<ObjIndex> parseFaceVertex(std::string_view token) noexcept {
    ObjIndex idx{};
    const std::size_t s0 = token.find('/');
    if (s0 == std::string_view::npos) {
        const auto pos = parseInt(token);
        if (!pos) {
            return std::nullopt;
        }
        idx.m_position = *pos;
        return idx;
    }
    const std::size_t s1 = token.find('/', s0 + 1);
    const auto pos = parseInt(token.substr(0, s0));
    if (!pos) {
        return std::nullopt;
    }
    idx.m_position = *pos;
    if (s1 == std::string_view::npos) {
        if (s0 + 1 < token.size()) {
            const auto tc = parseInt(token.substr(s0 + 1));
            if (!tc) {
                return std::nullopt;
            }
            idx.m_texcoord = *tc;
        }
        return idx;
    }
    if (s1 > s0 + 1) {
        const auto tc = parseInt(token.substr(s0 + 1, s1 - s0 - 1));
        if (!tc) {
            return std::nullopt;
        }
        idx.m_texcoord = *tc;
    }
    if (s1 + 1 < token.size()) {
        const auto nm = parseInt(token.substr(s1 + 1));
        if (!nm) {
            return std::nullopt;
        }
        idx.m_normal = *nm;
    }
    return idx;
}

// ── Mesh flush ────────────────────────────────────────────────────────────

[[nodiscard]] bool flushMesh(PendingMesh& pending,
                             std::vector<MeshGroup>& out,
                             const std::string& materialName,
                             const std::vector<Vec3>& positions,
                             const std::vector<Vec3>& normals,
                             const std::vector<Vec2>& texcoords) {
    if (pending.m_indices.empty()) {
        return true;
    }

    std::unordered_map<Vertex, std::uint32_t, VertexHash, VertexEqual> unique;
    MeshData mesh;
    mesh.vertices.reserve(pending.m_indices.size());
    mesh.indices.reserve(pending.m_indices.size());

    // OBJ corners without an authored `vn` normal used to fall back to a flat
    // (0,1,0), which lit every non-horizontal surface with the wrong hemisphere
    // (vertical walls rendered black under analytic lights). Generate
    // area-weighted geometric normals per position instead.
    // A degenerate (zero-length) `vn` is no normal either: that corner takes the geometric normal
    // of its position like a corner without a `vn`, and every other authored normal is kept
    // (usd_to_aether/geometry.py applies the same rule to USD meshes).
    const auto hasAuthoredNormal = [&normals](const ObjIndex& oi) {
        const std::int32_t n = resolveIndex(oi.m_normal, normals.size());
        return n >= 0 && std::cmp_less(n, normals.size()) &&
               sm::dot(normals[static_cast<std::size_t>(n)], normals[static_cast<std::size_t>(n)]) > 0.0F;
    };
    bool anyMissingNormal = false;
    for (const ObjIndex& oi : pending.m_indices) {
        if (!hasAuthoredNormal(oi)) {
            anyMissingNormal = true;
            break;
        }
    }
    std::unordered_map<std::int32_t, Vec3> geometricNormals;
    if (anyMissingNormal) {
        for (std::size_t tri = 0; tri + 2 < pending.m_indices.size(); tri += 3) {
            const std::int32_t p0 = resolveIndex(pending.m_indices[tri + 0].m_position, positions.size());
            const std::int32_t p1 = resolveIndex(pending.m_indices[tri + 1].m_position, positions.size());
            const std::int32_t p2 = resolveIndex(pending.m_indices[tri + 2].m_position, positions.size());
            if (p0 < 0 || p1 < 0 || p2 < 0) {
                continue;
            }
            const Vec3 fn =
                sm::cross(positions[static_cast<std::size_t>(p1)] - positions[static_cast<std::size_t>(p0)],
                          positions[static_cast<std::size_t>(p2)] - positions[static_cast<std::size_t>(p0)]);
            geometricNormals[p0] += fn;
            geometricNormals[p1] += fn;
            geometricNormals[p2] += fn;
        }
    }

    for (const ObjIndex& oi : pending.m_indices) {
        const std::int32_t p = resolveIndex(oi.m_position, positions.size());
        const std::int32_t n = resolveIndex(oi.m_normal, normals.size());
        const std::int32_t t = resolveIndex(oi.m_texcoord, texcoords.size());

        if (p < 0 || std::cmp_greater_equal(p, positions.size())) {
            return false;
        }

        const Vec3 pos = positions[static_cast<std::size_t>(p)];
        Vec3 nrm = Vec3(0.0F, 1.0F, 0.0F);
        if (hasAuthoredNormal(oi)) {
            nrm = normals[static_cast<std::size_t>(n)];
        } else if (const auto gn = geometricNormals.find(p); gn != geometricNormals.end()) {
            const float len2 = gn->second.x * gn->second.x + gn->second.y * gn->second.y + gn->second.z * gn->second.z;
            if (len2 > 1.0e-16F) {
                nrm = sm::normalize(gn->second);
            }
        }
        const Vec2 uv =
            (t >= 0 && std::cmp_less(t, texcoords.size())) ? texcoords[static_cast<std::size_t>(t)] : Vec2{0.0F, 0.0F};

        const Vertex v{.position = pos, .normal = nrm, .uv = uv};

        const auto [it, inserted] = unique.emplace(v, static_cast<std::uint32_t>(mesh.vertices.size()));
        if (inserted) {
            mesh.vertices.push_back(v);
        }
        mesh.indices.push_back(it->second);
    }

    out.push_back(MeshGroup{.name = pending.m_name, .materialName = materialName, .mesh = std::move(mesh)});
    pending.m_indices.clear();
    return true;
}

} // namespace

std::optional<std::vector<MeshGroup>> ObjImporter::parse(const std::filesystem::path& path) {
    std::ifstream file(path);
    if (!file) {
        return std::nullopt;
    }

    std::vector<Vec3> positions;
    std::vector<Vec3> normals;
    std::vector<Vec2> texcoords;
    std::vector<MeshGroup> groups;
    PendingMesh pending{.m_name = path.stem().string(), .m_indices = {}};
    // The `usemtl` name in effect for the pending sub-mesh. OBJ state
    // semantics: it persists across `o` / `g` until the next `usemtl`.
    std::string materialName;

    std::string line;
    while (std::getline(file, line)) {
        const std::string trimmed = trim(line);
        if (trimmed.empty() || trimmed[0] == '#') {
            continue;
        }

        std::istringstream ss(trimmed);
        std::string kw;
        ss >> kw;

        if (kw == "v") {
            Vec3 p{};
            if (parseVec3(ss, p)) {
                positions.push_back(p);
            }
        } else if (kw == "vn") {
            Vec3 n{};
            if (parseVec3(ss, n)) {
                // A degenerate `vn` stays the zero vector, so it is recognised as "no normal".
                normals.push_back(sm::dot(n, n) > 0.0F ? sm::normalize(n) : Vec3{0.0F, 0.0F, 0.0F});
            }
        } else if (kw == "vt") {
            Vec2 uv{};
            if (parseVec2(ss, uv)) {
                texcoords.push_back(uv);
            }
        } else if (kw == "usemtl") {
            // OBJ material definitions are never imported - materials are
            // assigned exclusively by the scene file. usemtl still acts as a
            // sub-mesh boundary, and its name is kept as the sub-mesh's
            // material label: it is the only thing distinguishing the pieces of
            // a multi-material OBJ, and the scene addresses them by it.
            if (!flushMesh(pending, groups, materialName, positions, normals, texcoords)) {
                return std::nullopt;
            }
            std::string name;
            std::getline(ss, name);
            materialName = trim(name);
        } else if (kw == "o" || kw == "g") {
            if (!flushMesh(pending, groups, materialName, positions, normals, texcoords)) {
                return std::nullopt;
            }
            std::string name;
            std::getline(ss, name);
            pending.m_name = trim(name);
            if (pending.m_name.empty()) {
                pending.m_name = path.stem().string();
            }
        } else if (kw == "f") {
            // Only triangles are supported; non-triangle faces are skipped.
            std::string t0;
            std::string t1;
            std::string t2;
            std::string extra;
            if (!(ss >> t0 >> t1 >> t2)) {
                continue;
            }
            if (ss >> extra) {
                continue;
            }
            const auto v0 = parseFaceVertex(t0);
            const auto v1 = parseFaceVertex(t1);
            const auto v2 = parseFaceVertex(t2);
            if (!v0 || !v1 || !v2) {
                return std::nullopt;
            }
            pending.m_indices.push_back(*v0);
            pending.m_indices.push_back(*v1);
            pending.m_indices.push_back(*v2);
        }
    }

    if (!flushMesh(pending, groups, materialName, positions, normals, texcoords)) {
        return std::nullopt;
    }

    return groups;
}

} // namespace aether
