"""Restricted, explicit Catmull--Clark refinement for Aether scene importers.

References: Catmull/Clark face/edge/interior-vertex rules and OpenSubdiv 3.6.1 boundary
crease/corner rules, checked against Blender's finite evaluator. This is deliberately not a
crease/hole/general OpenSubdiv implementation. The USD adapter rejects those unsupported
source features before calling this module. UVs and normals are refined on their own indexed
topology so seams become boundaries instead of being welded by position.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .format import ConversionError
from .model import Face, Mesh


@dataclass
class Topology:
    values: list[tuple[float, ...]]
    faces: list[Face]


def _average(values: list[tuple[float, ...]]) -> tuple[float, ...]:
    if not values:
        raise ConversionError("cannot average an empty point set")
    count = len(values)
    return tuple(sum(components) / count for components in zip(*values))


def _refine(topology: Topology, preserve: frozenset[int] = frozenset()) -> Topology:
    values = topology.values
    faces = topology.faces
    face_points = [_average([values[vertex] for vertex in face.positions]) for face in faces]
    edge_faces: dict[tuple[int, int], list[int]] = {}
    vertex_faces: list[list[int]] = [[] for _ in values]
    for face_index, face in enumerate(faces):
        if len(set(face.positions)) != len(face.positions):
            raise ConversionError("a subdivision face repeats a vertex")
        for vertex in face.positions:
            vertex_faces[vertex].append(face_index)
        for corner, vertex in enumerate(face.positions):
            following = face.positions[(corner + 1) % len(face.positions)]
            key = (min(vertex, following), max(vertex, following))
            edge_faces.setdefault(key, []).append(face_index)
    if any(len(adjacent) > 2 for adjacent in edge_faces.values()):
        raise ConversionError("non-manifold subdivision edge has more than two faces")

    vertex_edges: list[list[tuple[int, int]]] = [[] for _ in values]
    for key in edge_faces:
        vertex_edges[key[0]].append(key)
        vertex_edges[key[1]].append(key)
    edge_midpoints = {key: _average([values[key[0]], values[key[1]]]) for key in edge_faces}
    edge_points = {}
    for key, adjacent in edge_faces.items():
        if len(adjacent) == 1:
            edge_points[key] = edge_midpoints[key]
        else:
            edge_points[key] = _average([
                values[key[0]], values[key[1]], face_points[adjacent[0]], face_points[adjacent[1]],
            ])

    next_vertices = list(values)
    for vertex, adjacent_faces in enumerate(vertex_faces):
        adjacent_edges = vertex_edges[vertex]
        if vertex in preserve or (not adjacent_faces and not adjacent_edges):
            continue
        boundary = [key for key in adjacent_edges if len(edge_faces[key]) == 1]
        if boundary:
            if len(adjacent_faces) <= 1:
                # A topological corner has no ordinary boundary crease to smooth.
                continue
            if len(boundary) != 2:
                # Non-manifold boundary/corner vertices retain their authored position.
                continue
            # OpenSubdiv `assignCreaseMaskForVertex`: ordinary boundary crease.
            neighbors = [key[0] if key[1] == vertex else key[1] for key in boundary]
            next_vertices[vertex] = tuple(
                0.75 * values[vertex][axis] +
                0.125 * values[neighbors[0]][axis] +
                0.125 * values[neighbors[1]][axis]
                for axis in range(len(values[vertex]))
            )
            continue
        n = len(adjacent_faces)
        if n == 0:
            continue
        if len(adjacent_edges) != n:
            raise ConversionError("non-manifold subdivision vertex has different face/edge counts")
        face_average = _average([face_points[index] for index in adjacent_faces])
        edge_average = _average([edge_midpoints[key] for key in adjacent_edges])
        next_vertices[vertex] = tuple(
            ((n - 3.0) / n) * values[vertex][axis] +
            (1.0 / n) * face_average[axis] +
            (2.0 / n) * edge_average[axis]
            for axis in range(len(values[vertex]))
        )

    next_values = next_vertices
    edge_indices = {}
    for key, point in edge_points.items():
        edge_indices[key] = len(next_values)
        next_values.append(point)
    face_indices = {}
    for face_index, point in enumerate(face_points):
        face_indices[face_index] = len(next_values)
        next_values.append(point)
    next_faces = []
    for face_index, face in enumerate(faces):
        for corner, vertex in enumerate(face.positions):
            following = face.positions[(corner + 1) % len(face.positions)]
            previous = face.positions[(corner - 1) % len(face.positions)]
            next_key = (min(vertex, following), max(vertex, following))
            previous_key = (min(vertex, previous), max(vertex, previous))
            next_faces.append(Face(
                (vertex, edge_indices[next_key], face_indices[face_index], edge_indices[previous_key]),
                material=face.material, group=face.group,
            ))
    return Topology(next_values, next_faces)


def _channel(faces: list[Face], attribute: str) -> Topology | None:
    indices = [getattr(face, attribute) for face in faces]
    if all(not value for value in indices):
        return None
    if any(not value for value in indices):
        raise ConversionError(f"subdivision with partially authored {attribute} is unsupported")
    return Topology([], [Face(value, material=face.material, group=face.group)
                         for value, face in zip(indices, faces)])


def _corner_values(position: Topology, channel: Topology | None) -> frozenset[int]:
    """CornersPlus1: corners plus junctions of three or more face-varying regions."""

    if channel is None:
        return frozenset()
    position_faces = {}
    channel_faces = {}
    position_values: dict[int, set[int]] = {}
    for position_face, channel_face in zip(position.faces, channel.faces):
        for corner, position_vertex in enumerate(position_face.positions):
            value = channel_face.positions[corner]
            position_faces[position_vertex] = position_faces.get(position_vertex, 0) + 1
            channel_faces[value] = channel_faces.get(value, 0) + 1
            position_values.setdefault(position_vertex, set()).add(value)
    preserve = {value for value, count in channel_faces.items() if count <= 1}
    for vertex, values in position_values.items():
        if position_faces.get(vertex, 0) <= 1 or len(values) >= 3:
            preserve.update(values)
    return frozenset(preserve)


def subdivide_mesh(mesh: Mesh, levels: int) -> None:
    """Refine positions and all indexed UV/normal channels in place, exactly `levels` times."""

    if levels < 0:
        raise ConversionError("subdivision level must not be negative")
    if levels == 0:
        return
    position = Topology(mesh.positions, mesh.faces)
    uv = _channel(mesh.faces, "texcoords")
    normal = _channel(mesh.faces, "normals")
    if uv is not None:
        uv.values = list(mesh.texcoords)
    if normal is not None:
        normal.values = list(mesh.normals)
    uv_corners = _corner_values(position, uv)
    normal_corners = _corner_values(position, normal)
    for _ in range(levels):
        position = _refine(position)
        if uv is not None:
            uv = _refine(uv, uv_corners)
        if normal is not None:
            normal = _refine(normal, normal_corners)
    mesh.positions = position.values
    mesh.texcoords = uv.values if uv is not None else []
    mesh.normals = normal.values if normal is not None else []
    result = []
    for index, face in enumerate(position.faces):
        result.append(Face(face.positions,
                           uv.faces[index].positions if uv is not None else (),
                           normal.faces[index].positions if normal is not None else (),
                           face.material, face.group))
    if normal is not None:
        normalized = []
        for value in mesh.normals:
            length = math.sqrt(sum(component * component for component in value))
            if length <= 0.0 or not math.isfinite(length):
                raise ConversionError(f"{mesh.name}: zero normal after subdivision")
            normalized.append(tuple(component / length for component in value))
        mesh.normals = normalized
    mesh.faces = result
