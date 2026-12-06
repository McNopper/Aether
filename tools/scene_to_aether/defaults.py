"""Canonical OpenPBR Surface 1.1.2 defaults and binding policy shared by all frontends.

Every value is the specification's default in the specification's unit. OpenPBR Surface carries
lengths in centimetres and the thin-film thickness in micrometres (OpenPBR Surface 1.1.2,
Parameter reference); Aether stores every parameter exactly so and never rescales one.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from .format import format_value, write_toml
from .model import Scene

DEFAULT_MATERIAL = "openpbr_default"
DEFAULT_LIBRARY = "openpbr_default.materials.toml"
DEFAULT_VALUES = {
    "base_weight": 1.0,
    "base_color": [0.8, 0.8, 0.8],
    "base_diffuse_roughness": 0.0,
    "base_metalness": 0.0,
    "specular_weight": 1.0,
    "specular_color": [1.0, 1.0, 1.0],
    "specular_roughness": 0.3,
    "specular_roughness_anisotropy": 0.0,
    "specular_ior": 1.5,
    "transmission_weight": 0.0,
    "transmission_color": [1.0, 1.0, 1.0],
    "transmission_depth": 0.0,  # OpenPBR default: 0 (cm)
    "transmission_scatter": [0.0, 0.0, 0.0],
    "transmission_scatter_anisotropy": 0.0,
    "transmission_dispersion_scale": 0.0,
    "transmission_dispersion_abbe_number": 20.0,
    "subsurface_weight": 0.0,
    "subsurface_color": [0.8, 0.8, 0.8],
    "subsurface_radius": 1.0,  # OpenPBR default: 1 (cm)
    "subsurface_radius_scale": [1.0, 0.5, 0.25],
    "subsurface_scatter_anisotropy": 0.0,
    "fuzz_weight": 0.0,
    "fuzz_color": [1.0, 1.0, 1.0],
    "fuzz_roughness": 0.5,
    "coat_weight": 0.0,
    "coat_color": [1.0, 1.0, 1.0],
    "coat_roughness": 0.0,
    "coat_roughness_anisotropy": 0.0,
    "coat_ior": 1.6,
    "coat_darkening": 1.0,
    "thin_film_weight": 0.0,
    "thin_film_thickness": 0.5,  # OpenPBR default: 0.5 (um)
    "thin_film_ior": 1.4,
    "emission_luminance": 0.0,
    "emission_color": [1.0, 1.0, 1.0],
    "geometry_opacity": 1.0,
    "geometry_thin_walled": False,
}


def write_default_openpbr(path: Path) -> None:
    """Write the explicit default as an ordinary Aether material library."""

    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ['model = "openpbr"', 'colorspace = "lin_rec709_scene"', "", "[openpbr_default]"]
    lines.extend(f"{key} = {format_value(value)}" for key, value in DEFAULT_VALUES.items())
    write_toml(path, lines)


def bind_default_material(scene: Scene) -> bool:
    """Bind only otherwise-unbound faces/nodes; return whether the default is used."""

    default_meshes = set()
    for mesh in scene.meshes:
        for index, face in enumerate(mesh.faces):
            if not face.material:
                mesh.faces[index] = replace(face, material=DEFAULT_MATERIAL)
                default_meshes.add(mesh.name)
    for node in scene.nodes:
        if node.mesh in default_meshes and not node.material:
            node.material = DEFAULT_MATERIAL
    used = bool(default_meshes)
    if used and DEFAULT_LIBRARY not in scene.material_libraries:
        scene.material_libraries.append(DEFAULT_LIBRARY)
    return used
