"""Resolve composed OpenPBR values and apply them to MaterialX conversion results."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any

from pxr import Usd, UsdShade

from mtlx_to_aether import mtlx_to_toml as mtlx


@dataclass(frozen=True)
class ProducedValue:
    value: Any
    producer: str


def _is_openpbr(shader: UsdShade.Shader) -> bool:
    if not shader:
        return False
    identifier = str(shader.GetIdAttr().Get() or "")
    return identifier in {"open_pbr_surface", "openpbr_surface"} or identifier.endswith(
        "open_pbr_surface_surfaceshader"
    )


def _surface_for_material(stage: Usd.Stage, material: UsdShade.Material) -> UsdShade.Shader:
    candidates: list[UsdShade.Shader] = []
    for output in material.GetOutputs():
        for target in output.GetAttr().GetConnections():
            prim = stage.GetPrimAtPath(target.GetPrimPath())
            if prim and prim.IsA(UsdShade.Shader):
                shader = UsdShade.Shader(prim)
                if _is_openpbr(shader):
                    candidates.append(shader)
    if not candidates:
        for prim in Usd.PrimRange(material.GetPrim()):
            if prim.IsA(UsdShade.Shader):
                shader = UsdShade.Shader(prim)
                if _is_openpbr(shader):
                    candidates.append(shader)
    unique = {shader.GetPath().pathString: shader for shader in candidates}
    if len(unique) != 1:
        raise mtlx.MaterialXError(
            f"{material.GetPath()}: expected one OpenPBR surface, found {sorted(unique)}"
        )
    return next(iter(unique.values()))


def _plain_value(value: Any) -> Any:
    if isinstance(value, (str, bool, int, float)) or value is None:
        return value
    try:
        return [float(component) for component in value]
    except TypeError:
        return value


def composed_openpbr_values(stage: Usd.Stage) -> dict[str, dict[str, ProducedValue]]:
    """Return actual composed values, following Material interface-input connections.

    A graph output with no constant value is deliberately absent: the MaterialX graph baker
    remains responsible for it. A direct value beside a broken connection is returned when USD
    identifies that direct attribute as the value producer.
    """

    result: dict[str, dict[str, ProducedValue]] = {}
    for prim in stage.Traverse():
        if not prim.IsA(UsdShade.Material):
            continue
        material = UsdShade.Material(prim)
        surface = _surface_for_material(stage, material)
        values: dict[str, ProducedValue] = {}
        for inp in surface.GetInputs():
            name = inp.GetBaseName()
            direct = inp.GetAttr().Get()
            attrs = inp.GetValueProducingAttributes()
            producing = [(attr, attr.Get()) for attr in attrs if attr.Get() is not None]
            if len(producing) > 1:
                raise mtlx.MaterialXError(
                    f"{inp.GetAttr().GetPath()}: multiple composed value producers are not representable"
                )
            if producing:
                attr, value = producing[0]
            elif not attrs and direct is not None:
                attr, value = inp.GetAttr(), direct
            else:
                continue
            if name not in mtlx.PARAMETER_FIELDS:
                raise mtlx.MaterialXError(
                    f"{attr.GetPath()}: composed OpenPBR input '{name}' has no Aether scalar/color field"
                )
            values[name] = ProducedValue(_plain_value(value), attr.GetPath().pathString)
        if values:
            name = prim.GetName()
            if name in result:
                raise mtlx.MaterialXError(f"multiple composed OpenPBR materials are named '{name}'")
            result[name] = values
    return result


def _float32_bytes(value: Any) -> Any:
    if isinstance(value, list):
        return [_float32_bytes(v) for v in value]
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return struct.pack("<f", float(value))
    return value


def _converted_value(name: str, value: Any) -> Any:
    if name in mtlx.COLOR3_INPUTS:
        values = list(value)
        if len(values) != 3:
            raise mtlx.MaterialXError(f"{name}: expected three color components")
        return [float(v) for v in values]
    if name in mtlx.BOOL_INPUTS:
        return bool(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # OpenPBR values pass through verbatim, OpenPBR units included.
        return float(value)
    raise mtlx.MaterialXError(f"{name}: unsupported composed value {value!r}")


def apply_composed_values(
    library: mtlx.MaterialLibrary,
    values: dict[str, dict[str, ProducedValue]],
) -> dict[str, dict[str, dict[str, Any]]]:
    """Apply actual composed values to every UDIM variant and report genuine changes."""

    changes: dict[str, dict[str, dict[str, Any]]] = {}
    for material in library.materials:
        source_name = material.source_name or material.name
        for name, produced in values.get(source_name, {}).items():
            converted = _converted_value(name, produced.value)
            previous = getattr(material, name)
            texture = next((t for t in material.textures if t.input_name == name), None)
            if previous is not None and _float32_bytes(previous) == _float32_bytes(converted):
                continue
            if name in {"specular_roughness", "base_metalness"} and any(
                t.input_name in {"orm", "occlusion_roughness_metalness"} for t in material.textures
            ):
                raise mtlx.MaterialXError(
                    f"{material.name}: composed {name} overrides an ORM texture; apply it before baking"
                )
            if texture is not None:
                material.textures.remove(texture)
            setattr(material, name, converted)
            record = {"value": converted, "producer": produced.producer}
            if previous is not None:
                record["previous"] = previous
            if texture is not None:
                record["replaced_texture"] = texture.filename
            changes.setdefault(material.name, {})[name] = record
            material.notes.append(
                f"composed USD input {name} from {produced.producer} replaces the standalone MaterialX value"
            )
    return changes
