"""The single Aether scene/OBJ writer shared by the USD and glTF frontends."""

from __future__ import annotations

import math
from pathlib import Path

from .defaults import DEFAULT_MATERIAL, bind_default_material, write_default_openpbr
from .format import ConversionError, format_value, quote, unique_name, write_toml
from .model import Face, Mesh, Scene


def _check_floats(values, where: str) -> None:
    for value in values:
        if not math.isfinite(float(value)):
            raise ConversionError(f"{where}: non-finite value")


def _validate_mesh(mesh: Mesh) -> None:
    if not mesh.positions:
        raise ConversionError(f"{mesh.name}: mesh has no positions")
    if not mesh.faces:
        raise ConversionError(f"{mesh.name}: mesh has no faces")
    for point in mesh.positions:
        if len(point) != 3:
            raise ConversionError(f"{mesh.name}: position is not three-component")
        _check_floats(point, mesh.name)
    for uv in mesh.texcoords:
        if len(uv) != 2:
            raise ConversionError(f"{mesh.name}: UV is not two-component")
        _check_floats(uv, mesh.name)
    for normal in mesh.normals:
        if len(normal) != 3:
            raise ConversionError(f"{mesh.name}: normal is not three-component")
        _check_floats(normal, mesh.name)
    for face in mesh.faces:
        count = len(face.positions)
        if count < 3:
            raise ConversionError(f"{mesh.name}: polygon has fewer than three corners")
        if face.texcoords and len(face.texcoords) != count:
            raise ConversionError(f"{mesh.name}: UV corner count differs from position corners")
        if face.normals and len(face.normals) != count:
            raise ConversionError(f"{mesh.name}: normal corner count differs from position corners")
        for label, indices, size in (
            ("position", face.positions, len(mesh.positions)),
            ("UV", face.texcoords, len(mesh.texcoords)),
            ("normal", face.normals, len(mesh.normals)),
        ):
            for index in indices:
                if index < 0 or index >= size:
                    raise ConversionError(f"{mesh.name}: {label} index {index} is out of range")


def _corner(face: Face, corner: int) -> str:
    position = face.positions[corner] + 1
    uv = face.texcoords[corner] + 1 if face.texcoords else None
    normal = face.normals[corner] + 1 if face.normals else None
    if uv is not None and normal is not None:
        return f"{position}/{uv}/{normal}"
    if uv is not None:
        return f"{position}/{uv}"
    if normal is not None:
        return f"{position}//{normal}"
    return str(position)


def write_obj(mesh: Mesh, path: Path, object_name: str | None = None) -> None:
    """Write triangles while retaining independent position/UV/normal indexing."""

    _validate_mesh(mesh)
    lines = [f"o {object_name or mesh.name}"]
    lines.extend(f"v {p[0]!r} {p[1]!r} {p[2]!r}" for p in mesh.positions)
    lines.extend(f"vt {uv[0]!r} {uv[1]!r}" for uv in mesh.texcoords)
    lines.extend(f"vn {n[0]!r} {n[1]!r} {n[2]!r}" for n in mesh.normals)
    current_group = object_name or mesh.name
    current_material = ""
    for face in mesh.faces:
        group = face.group or object_name or mesh.name
        if group != current_group:
            current_group = group
            lines.append(f"g {current_group}")
        material = face.material or DEFAULT_MATERIAL
        if material != current_material:
            current_material = material
            lines.append(f"usemtl {current_material}")
        for corner in range(1, len(face.positions) - 1):
            lines.append("f " + " ".join((_corner(face, 0), _corner(face, corner), _corner(face, corner + 1))))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _bounds(mesh: Mesh) -> dict[str, list[float]]:
    return {
        "min": [min(point[axis] for point in mesh.positions) for axis in range(3)],
        "max": [max(point[axis] for point in mesh.positions) for axis in range(3)],
    }


def _validate_scene(scene: Scene) -> None:
    if scene.camera is None:
        raise ConversionError("the scene needs a selected camera; Aether has no implicit view")
    mesh_names = [mesh.name for mesh in scene.meshes]
    if len(mesh_names) != len(set(mesh_names)):
        raise ConversionError("duplicate mesh name in the intermediate representation")
    node_names = [node.name for node in scene.nodes]
    if len(node_names) != len(set(node_names)):
        raise ConversionError("duplicate node name in the intermediate representation")
    known_meshes = set(mesh_names)
    known_nodes = set(node_names)
    for node in scene.nodes:
        if node.parent and node.parent not in known_nodes:
            raise ConversionError(f"{node.name}: unknown parent '{node.parent}'")
        if node.mesh and node.mesh not in known_meshes:
            raise ConversionError(f"{node.name}: unknown mesh '{node.mesh}'")
        _check_floats((*node.translate, *node.rotate, *node.scale), node.name)
        if any(value < 0.0 for value in node.scale):
            raise ConversionError(
                f"{node.name}: negative scale needs an importer-created reversed-winding mesh variant"
            )
    if scene.camera.vertical_field_of_view <= 0.0 or scene.camera.vertical_field_of_view >= 180.0:
        raise ConversionError("camera vertical_field_of_view must be between 0 and 180 degrees")
    if "environment_rotation" in scene.render:
        try:
            rotation = tuple(float(value) for value in scene.render["environment_rotation"])
        except (TypeError, ValueError) as error:
            raise ConversionError("environment_rotation must contain four finite numbers") from error
        if len(rotation) != 4 or any(not math.isfinite(value) for value in rotation):
            raise ConversionError("environment_rotation must contain four finite numbers")
        if sum(value * value for value in rotation) <= 0.0:
            raise ConversionError("environment_rotation must be nonzero")


def write_scene(scene: Scene, scene_path: Path) -> list[Path]:
    """Validate and write a complete scene, returning every file written."""

    _validate_scene(scene)
    scene_path = Path(scene_path)
    scene_path.parent.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    if bind_default_material(scene):
        default_path = scene_path.parent / "openpbr_default.materials.toml"
        write_default_openpbr(default_path)
        written.append(default_path)
    used_obj_names: set[str] = set()
    mesh_blocks: list[dict[str, object]] = []
    for mesh in scene.meshes:
        output_name = unique_name(mesh.output_name or mesh.name, used_obj_names)
        obj_path = scene_path.parent / f"{output_name}.obj"
        write_obj(mesh, obj_path)
        written.append(obj_path)
        mesh_blocks.append({"name": mesh.name, "path": obj_path.name, "bounds": _bounds(mesh)})

    lines: list[str] = []
    if scene.material_libraries:
        lines.append("material_libraries = [" + ", ".join(quote(p) for p in scene.material_libraries) + "]")
        lines.append("")
    if scene.render:
        lines.append("[render]")
        lines.extend(f"{key} = {format_value(value)}" for key, value in scene.render.items())
        lines.append("")
    camera = scene.camera
    assert camera is not None
    lines.append("[camera]")
    lines.append(f"translate = {format_value(camera.translate)}")
    lines.append(f"rotate = {format_value(camera.rotate)}")
    lines.append(f"vertical_field_of_view = {format_value(camera.vertical_field_of_view)}")
    lines.append(f"ev100 = {format_value(camera.ev100)}")
    if camera.exposure_compensation_ev is not None:
        lines.append(f"exposure_compensation_ev = {format_value(camera.exposure_compensation_ev)}")
    if camera.lens_radius is not None:
        lines.append(f"lens_radius = {format_value(camera.lens_radius)}")
    if camera.focus_distance is not None:
        lines.append(f"focus_distance = {format_value(camera.focus_distance)}")
    lines.append("")
    if scene.tonemap:
        lines.append("[tonemap]")
        lines.extend(f"{key} = {format_value(value)}" for key, value in scene.tonemap.items())
        lines.append("")
    lines.append("[meta]")
    lines.append(f"generator = {quote(scene.generator)}")
    lines.extend(f"{key} = {format_value(value)}" for key, value in scene.meta.items())
    lines.append("")
    for block in mesh_blocks:
        lines.append("[[mesh]]")
        lines.extend(f"{key} = {format_value(value)}" for key, value in block.items())
        lines.append("")
    mesh_by_name = {mesh.name: mesh for mesh in scene.meshes}
    for node in scene.nodes:
        lines.append("[[node]]")
        block: dict[str, object] = {"id": node.name}
        if node.parent:
            block["parent"] = node.parent
        block.update(translate=node.translate, rotate=node.rotate, scale=node.scale)
        material = node.material
        material_map = dict(node.materials)
        if node.mesh:
            block["mesh"] = node.mesh
            used_materials = sorted({face.material for face in mesh_by_name[node.mesh].faces if face.material})
            if used_materials and material not in used_materials:
                material = used_materials[0]
            if len(used_materials) > 1 or material_map:
                for name in used_materials:
                    material_map.setdefault(name, name)
        if material:
            block["material"] = material
        if material_map:
            block["materials"] = material_map
        if node.matte:
            block["matte"] = True
        lines.extend(f"{key} = {format_value(value)}" for key, value in block.items())
        lines.append("")
    for light in scene.lights:
        lines.append("[[light]]")
        block = {field: value for field, value in vars(light).items() if value is not None}
        lines.extend(f"{key} = {format_value(value)}" for key, value in block.items())
        lines.append("")
    write_toml(scene_path, lines)
    written.append(scene_path)
    return written
