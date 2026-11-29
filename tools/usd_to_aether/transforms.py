"""Typed OpenUSD transform extraction into the shared Aether IR."""

from __future__ import annotations

from pxr import Gf

from scene_to_aether.transform import matrix_to_trs as decompose_matrix


def matrix_to_aether(matrix: Gf.Matrix4d, meters_per_unit: float = 1.0) -> list[float]:
    """Return a row-major, column-vector matrix in Aether's metre convention."""

    transposed = matrix.GetTranspose()
    values = [float(transposed[row][column]) for row in range(4) for column in range(4)]
    for index in (3, 7, 11):
        values[index] *= meters_per_unit
    return values


def matrix_to_trs(
    matrix: Gf.Matrix4d, *, meters_per_unit: float = 1.0, name: str = "transform"
) -> tuple[tuple[float, float, float], tuple[float, float, float, float], tuple[float, float, float]]:
    """Convert USD's row-vector matrix to Aether's column-vector convention and check TRS."""

    translate, rotate, scale = decompose_matrix(matrix_to_aether(matrix, meters_per_unit), name)
    return translate, rotate, scale
