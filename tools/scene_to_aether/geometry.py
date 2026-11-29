"""Geometry utilities shared by source-format importers."""

from __future__ import annotations

import math
from collections.abc import Sequence

from .model import Face, Vec3


def generate_normals(positions: Sequence[Vec3], faces: Sequence[Face]) -> list[Vec3]:
    """Area-weighted per-position normals over the writer's fan triangulation."""

    accumulated = [[0.0, 0.0, 0.0] for _ in positions]
    for face in faces:
        ids = face.positions
        for corner in range(1, len(ids) - 1):
            a, b, c = (positions[ids[index]] for index in (0, corner, corner + 1))
            ab = tuple(b[i] - a[i] for i in range(3))
            ac = tuple(c[i] - a[i] for i in range(3))
            cross = (ab[1] * ac[2] - ab[2] * ac[1],
                     ab[2] * ac[0] - ab[0] * ac[2],
                     ab[0] * ac[1] - ab[1] * ac[0])
            for vertex in (ids[0], ids[corner], ids[corner + 1]):
                for axis in range(3):
                    accumulated[vertex][axis] += cross[axis]
    result = []
    for normal in accumulated:
        length = math.sqrt(sum(value * value for value in normal))
        result.append(tuple(value / length for value in normal) if length > 0.0 else (0.0, 1.0, 0.0))
    return result
