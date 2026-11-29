"""Small dependency-free TRS/matrix helpers for text-based scene importers."""

from __future__ import annotations

import math
from collections.abc import Sequence

from .format import ConversionError
from .model import Quat, Vec3


def normalize_quaternion(value: Sequence[float]) -> Quat:
    if len(value) != 4:
        raise ConversionError("quaternion must have four components")
    length = math.sqrt(sum(float(v) * float(v) for v in value))
    if length <= 0.0 or not math.isfinite(length):
        raise ConversionError("quaternion is zero or non-finite")
    return tuple(float(v) / length for v in value)


def multiply(a: Sequence[float], b: Sequence[float]) -> list[float]:
    """Multiply row-major 4x4 matrices."""
    if len(a) != 16 or len(b) != 16:
        raise ConversionError("matrix must have sixteen components")
    return [sum(a[row * 4 + k] * b[k * 4 + column] for k in range(4))
            for row in range(4) for column in range(4)]


def quaternion_matrix(value: Sequence[float]) -> list[float]:
    x, y, z, w = normalize_quaternion(value)
    return [
        1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w), 0.0,
        2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w), 0.0,
        2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y), 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]


def trs_matrix(translate: Sequence[float], rotate: Sequence[float], scale: Sequence[float]) -> list[float]:
    rotation = quaternion_matrix(rotate)
    for row in range(3):
        for column in range(3):
            rotation[row * 4 + column] *= float(scale[column])
    rotation[3] = float(translate[0])
    rotation[7] = float(translate[1])
    rotation[11] = float(translate[2])
    return rotation


def quaternion_product(left: Sequence[float], right: Sequence[float]) -> Quat:
    """Hamilton product in Aether's xyzw order."""
    lx, ly, lz, lw = normalize_quaternion(left)
    rx, ry, rz, rw = normalize_quaternion(right)
    return normalize_quaternion((
        lw * rx + lx * rw + ly * rz - lz * ry,
        lw * ry - lx * rz + ly * rw + lz * rx,
        lw * rz + lx * ry - ly * rx + lz * rw,
        lw * rw - lx * rx - ly * ry - lz * rz,
    ))


def rotate_vector(quaternion: Sequence[float], vector: Sequence[float]) -> Vec3:
    rotation = quaternion_matrix(quaternion)
    return tuple(sum(rotation[row * 4 + column] * float(vector[column]) for column in range(3))
                 for row in range(3))


def compose_trs(
    parent: tuple[Sequence[float], Sequence[float], Sequence[float]],
    translate: Sequence[float], rotate: Sequence[float], scale: Sequence[float],
) -> tuple[Vec3, Quat, Vec3]:
    """Aether NodeGraph's actual parent-world composition, not general matrix multiplication."""

    parent_t, parent_r, parent_s = parent
    world_scale = tuple(float(parent_s[axis]) * float(scale[axis]) for axis in range(3))
    world_rotate = quaternion_product(parent_r, rotate)
    scaled_translation = tuple(float(parent_s[axis]) * float(translate[axis]) for axis in range(3))
    rotated_translation = rotate_vector(parent_r, scaled_translation)
    world_translate = tuple(float(parent_t[axis]) + rotated_translation[axis] for axis in range(3))
    return world_translate, world_rotate, world_scale


def assert_same_matrix(actual: Sequence[float], trs: tuple[Sequence[float], Sequence[float], Sequence[float]],
                       name: str) -> None:
    expected = trs_matrix(*trs)
    delta = max(abs(float(a) - float(b)) for a, b in zip(actual, expected))
    magnitude = max(1.0, max(abs(float(v)) for v in actual))
    if delta > 1.0e-5 * magnitude:
        raise ConversionError(
            f"{name}: editable hierarchy changes the source world transform (error {delta:g}); "
            "use exact world baking or remove hierarchy-induced shear"
        )


def matrix_to_trs(matrix: Sequence[float], name: str = "transform") -> tuple[Vec3, Quat, Vec3]:
    """Decompose row-major TRS content and reject shear/negative winding."""

    if len(matrix) != 16:
        raise ConversionError(f"{name}: matrix must have sixteen components")
    m = [float(v) for v in matrix]
    if any(not math.isfinite(v) for v in m):
        raise ConversionError(f"{name}: non-finite matrix")
    columns = [[m[row * 4 + column] for row in range(3)] for column in range(3)]
    scale = tuple(math.sqrt(sum(v * v for v in column)) for column in columns)
    if any(value <= 0.0 for value in scale):
        raise ConversionError(f"{name}: singular transform")
    determinant = (
        columns[0][0] * (columns[1][1] * columns[2][2] - columns[1][2] * columns[2][1])
        - columns[0][1] * (columns[1][0] * columns[2][2] - columns[1][2] * columns[2][0])
        + columns[0][2] * (columns[1][0] * columns[2][1] - columns[1][1] * columns[2][0])
    )
    if determinant < 0.0:
        raise ConversionError(f"{name}: negative determinant needs a reversed-winding mesh variant")
    unit = [[columns[column][row] / scale[column] for row in range(3)] for column in range(3)]
    shear = max(abs(sum(unit[a][axis] * unit[b][axis] for axis in range(3)))
                for a, b in ((0, 1), (0, 2), (1, 2)))
    if shear > 1.0e-5:
        raise ConversionError(f"{name}: matrix contains shear ({shear:g})")
    # Row-major rotation entries; unit[column][row] is the source column vector.
    r00, r01, r02 = unit[0][0], unit[1][0], unit[2][0]
    r10, r11, r12 = unit[0][1], unit[1][1], unit[2][1]
    r20, r21, r22 = unit[0][2], unit[1][2], unit[2][2]
    trace = r00 + r11 + r22
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        quat = ((r21 - r12) / s, (r02 - r20) / s, (r10 - r01) / s, s * 0.25)
    elif r00 > r11 and r00 > r22:
        s = math.sqrt(1.0 + r00 - r11 - r22) * 2.0
        quat = (s * 0.25, (r01 + r10) / s, (r02 + r20) / s, (r21 - r12) / s)
    elif r11 > r22:
        s = math.sqrt(1.0 + r11 - r00 - r22) * 2.0
        quat = ((r01 + r10) / s, s * 0.25, (r12 + r21) / s, (r02 - r20) / s)
    else:
        s = math.sqrt(1.0 + r22 - r00 - r11) * 2.0
        quat = ((r02 + r20) / s, (r12 + r21) / s, s * 0.25, (r10 - r01) / s)
    translate = (m[3], m[7], m[11])
    recomposed = trs_matrix(translate, quat, scale)
    delta = max(abs(a - b) for a, b in zip(m, recomposed))
    magnitude = max(1.0, max(abs(v) for v in m))
    if delta > 1.0e-5 * magnitude:
        raise ConversionError(f"{name}: matrix is not TRS (round-trip error {delta:g})")
    return translate, normalize_quaternion(quat), scale
