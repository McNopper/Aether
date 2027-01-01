#ifndef AETHER_TYPES_ANIMATIONPOSE_HPP
#define AETHER_TYPES_ANIMATIONPOSE_HPP

#include <string>
#include <vector>

#include "aether/types/Math.hpp"

namespace aether {

/// The evaluated poses of the CPU animation evaluation - plain data.
///
/// `SkinPose` (ANI4) and `CameraPose` (ANI8) are what `aether::SceneAnimator`
/// returns (the reader layer, `aether/format/SceneAnimator.hpp`, includes this
/// header). They live in the plain-data layer because a pose is data, not a
/// read: the engine's headers and the renderers take the two types from here
/// and include no reader for them - the scene description interface (seam 1)
/// that `tools/check_seams.toml` checks. Nothing under `aether/types` includes
/// `aether/format`.

/// ANI4 - the evaluated pose of one `[[skin]]` binding at a point in time.
/// `skinMatrices[j]` is the LOCAL-space skin matrix of joint j,
/// `inverse(nodeWorld) * jointWorld_j * inverseBind_j` (row-major, `mul(M, v)`):
/// deformed vertices stay in the skinned mesh's own object space, so the
/// renderer's instance transform and its BLAS/TLAS pipeline are untouched
/// (the deformation is a per-frame BLAS refit of the vertex positions).
struct SkinPose {
    std::string nodeId;             ///< the skinned node (matches SkinDesc::nodeId)
    std::vector<Mat4> skinMatrices; ///< one per joint, in SkinDesc joint order
};

/// ANI8 - the evaluated camera placement at a point in time (world space).
/// The forward convention matches the static `[camera]` block consumers:
/// forward = `rotation * (0, 0, -1)`, up = `rotation * (0, 1, 0)`.
struct CameraPose {
    Vec3 position; ///< world-space eye position
    Quat rotation; ///< world orientation, slang-math order (x, y, z, w)
};

} // namespace aether
#endif // AETHER_TYPES_ANIMATIONPOSE_HPP
