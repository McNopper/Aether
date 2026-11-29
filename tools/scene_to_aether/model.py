"""Frontend-neutral scene representation used by USD and glTF importers.

The IR is already in Aether convention: metres, right-handed Y-up, -Z forward,
quaternions in xyzw order, and UV v=0 at the first image row. Importers perform
all source-unit/axis/UV conversions before constructing these records.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeAlias

Vec2: TypeAlias = tuple[float, float]
Vec3: TypeAlias = tuple[float, float, float]
Quat: TypeAlias = tuple[float, float, float, float]


@dataclass(frozen=True)
class Face:
    """One source polygon; the shared writer applies USD/Hydra fan triangulation."""

    positions: tuple[int, ...]
    texcoords: tuple[int, ...] = ()
    normals: tuple[int, ...] = ()
    material: str = ""
    group: str = ""


@dataclass
class Mesh:
    name: str
    positions: list[Vec3]
    faces: list[Face]
    texcoords: list[Vec2] = field(default_factory=list)
    normals: list[Vec3] = field(default_factory=list)
    output_name: str = ""
    source_path: str = ""

@dataclass
class Node:
    name: str
    parent: str = ""
    translate: Vec3 = (0.0, 0.0, 0.0)
    rotate: Quat = (0.0, 0.0, 0.0, 1.0)
    scale: Vec3 = (1.0, 1.0, 1.0)
    mesh: str = ""
    material: str = ""
    materials: dict[str, str] = field(default_factory=dict)
    # Arnold-compatible opaque primary-ray holdout; secondary/shadow rays still intersect it.
    matte: bool = False


@dataclass
class Camera:
    translate: Vec3
    rotate: Quat
    vertical_field_of_view: float
    ev100: float = 0.0
    exposure_compensation_ev: float | None = None
    lens_radius: float | None = None
    focus_distance: float | None = None


@dataclass
class Light:
    name: str
    type: str
    translate: Vec3
    rotate: Quat
    color: Vec3
    intensity: float
    unit: str
    color_space: str = "lin_rec709_scene"
    inner_angle: float | None = None
    outer_angle: float | None = None
    half_extents: list[float] | None = None
    range: float | None = None


@dataclass
class Scene:
    meshes: list[Mesh] = field(default_factory=list)
    nodes: list[Node] = field(default_factory=list)
    camera: Camera | None = None
    lights: list[Light] = field(default_factory=list)
    material_libraries: list[str] = field(default_factory=list)
    render: dict[str, object] = field(default_factory=dict)
    tonemap: dict[str, object] = field(default_factory=dict)
    meta: dict[str, object] = field(default_factory=dict)
    generator: str = "scene_to_aether/1"
    # Paths are retained for diagnostics only; the writer never reads source assets.
    source: Path | None = None
    # When true the importer baked exact world matrices into static mesh geometry because
    # editable TRS nodes cannot represent shear. This is provenance, never a render setting.
    flattened_world: bool = False
