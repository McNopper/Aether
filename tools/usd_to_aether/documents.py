"""Translate composed UsdShade/MaterialX networks to the existing MaterialX baker input."""

from __future__ import annotations

import copy
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from pxr import Sdf, Usd, UsdShade

from mtlx_to_aether import mtlx_graph, mtlx_to_toml as mtlx
from .materials import _is_openpbr, _surface_for_material


@dataclass
class MaterialDocument:
    name: str
    root: ET.Element
    source: Path
    duplicates: list[mtlx_graph.DuplicateInput]


_TYPES = {
    "bool": "boolean",
    "int": "integer",
    "float": "float",
    "float2": "vector2",
    "float3": "vector3",
    "color3f": "color3",
    "string": "string",
    "asset": "filename",
}
_SUFFIXES = ("_surfaceshader", "_color3", "_vector2", "_vector3", "_float", "_integer", "_boolean")


def _category(identifier: str) -> str:
    name = identifier[3:] if identifier.startswith("ND_") else identifier
    for suffix in _SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _node_type(shader: UsdShade.Shader) -> str:
    if _is_openpbr(shader):
        return "surfaceshader"
    outputs = shader.GetOutputs()
    if len(outputs) != 1:
        raise mtlx.MaterialXError(f"{shader.GetPath()}: expected one output, found {len(outputs)}")
    type_name = str(outputs[0].GetAttr().GetTypeName())
    if type_name not in _TYPES:
        raise mtlx.MaterialXError(f"{outputs[0].GetAttr().GetPath()}: unsupported output type {type_name}")
    return _TYPES[type_name]


def _literal(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, str)):
        return str(value)
    return ", ".join(str(float(component)) for component in value)


def _asset_path(attribute: Usd.Attribute, value: Sdf.AssetPath) -> str:
    if value.resolvedPath:
        return value.resolvedPath
    for spec in attribute.GetPropertyStack():
        if spec.layer is not None:
            return Sdf.ComputeAssetPathRelativeToLayer(spec.layer, value.path)
    raise mtlx.MaterialXError(f"{attribute.GetPath()}: cannot resolve asset '{value.path}'")


def _terminal_output(attribute: Usd.Attribute, material: UsdShade.Material,
                     seen: set[str]) -> Usd.Attribute | None:
    """Follow interface/NodeGraph outputs to the terminal shader output, with cycle rejection."""

    path = attribute.GetPath().pathString
    if path in seen:
        raise mtlx.MaterialXError(f"{path}: cycle in composed shader connections")
    seen.add(path)
    prim = attribute.GetPrim()
    if prim.IsA(UsdShade.Shader):
        return attribute
    if prim.IsA(UsdShade.NodeGraph):
        connections = attribute.GetConnections()
        if len(connections) != 1:
            raise mtlx.MaterialXError(f"{path}: NodeGraph output needs exactly one connection")
        target = connections[0]
        target_prim = prim.GetStage().GetPrimAtPath(target.GetPrimPath())
        return _terminal_output(target_prim.GetAttribute(target.GetName()), material, seen)
    if prim.IsA(UsdShade.Material):
        producers = UsdShade.Input(attribute).GetValueProducingAttributes()
        if not producers:
            return None
        if len(producers) != 1:
            raise mtlx.MaterialXError(f"{path}: multiple interface value producers")
        return _terminal_output(producers[0], material, seen)
    return None


def _write_input(element: ET.Element, inp: UsdShade.Input, material: UsdShade.Material) -> None:
    type_name = str(inp.GetAttr().GetTypeName())
    mapped_type = _TYPES.get(type_name)
    if mapped_type is None:
        raise mtlx.MaterialXError(f"{inp.GetAttr().GetPath()}: unsupported input type {type_name}")
    output = ET.SubElement(element, "input", {"name": inp.GetBaseName(), "type": mapped_type})
    attrs = inp.GetValueProducingAttributes()
    if len(attrs) > 1:
        raise mtlx.MaterialXError(f"{inp.GetAttr().GetPath()}: multiple value-producing attributes")
    direct = inp.GetAttr().Get()
    producer = attrs[0] if attrs else inp.GetAttr()
    if attrs:
        value = producer.Get()
        if value is not None:
            output.set("value", _asset_path(producer, value) if isinstance(value, Sdf.AssetPath) else _literal(value))
        else:
            terminal = _terminal_output(producer, material, set())
            if terminal is not None:
                source_prim = terminal.GetPrim()
                if not source_prim.IsA(UsdShade.Shader):
                    raise mtlx.MaterialXError(
                        f"{inp.GetAttr().GetPath()}: terminal producer is not a shader: {source_prim.GetPath()}"
                    )
                if not source_prim.GetPath().HasPrefix(material.GetPrim().GetPath()):
                    raise mtlx.MaterialXError(
                        f"{inp.GetAttr().GetPath()}: external graph source {source_prim.GetPath()}"
                    )
                output.set("nodename", source_prim.GetName())
                source_name = terminal.GetName().split(":")[-1]
                if source_name != "out":
                    output.set("output", source_name)
    elif direct is not None:
        output.set("value", _asset_path(producer, direct) if isinstance(direct, Sdf.AssetPath) else _literal(direct))
    color_space = producer.GetMetadata("colorSpace")
    if color_space:
        output.set("colorspace", str(color_space))
    unit = producer.GetMetadata("unit")
    if unit:
        output.set("unit", str(unit))


def _apply_duplicate_input_policy(root: ET.Element, source: Path, policy: str) -> list[mtlx_graph.DuplicateInput]:
    """Report raw MaterialX duplicates; optionally recover the explicitly selected last input.

    MaterialX 1.39's XML reader retains the first child and skips later duplicates, so the composed
    USD stage already implements ``first``. ``last`` is an opt-in compatibility reading for assets
    whose authoring renderer retained the later declaration; it is not stock OpenUSD precedence.
    """

    if policy not in mtlx_graph.DUPLICATE_POLICIES:
        raise ValueError(f"duplicate policy must be one of {mtlx_graph.DUPLICATE_POLICIES}")
    if not source.exists():
        return []
    try:
        original = ET.fromstring(mtlx_graph._escape_udim(source.read_bytes()))
    except ET.ParseError as error:
        raise mtlx.MaterialXParseError(f"{source}: cannot parse duplicate-input source: {error}") from error
    records = []
    selected = {}
    for node in original.iter():
        name = node.get("name")
        if not name:
            continue
        inputs = [child for child in node if child.tag == "input"]
        counts = Counter(child.get("name") for child in inputs)
        for input_name, count in counts.items():
            if count <= 1:
                continue
            declarations = [child for child in inputs if child.get("name") == input_name]
            if policy == "error":
                raise mtlx.MaterialXGraphError(
                    f"{source}: duplicate input '{input_name}' on '{name}' ({count} declarations)"
                )
            records.append(mtlx_graph.DuplicateInput(
                node=f"{node.tag} '{name}'", input=input_name, declarations=count,
                resolution=policy,
                identical=len({mtlx_graph._declaration_key(item) for item in declarations}) == 1,
            ))
            if policy == "last":
                selected[(name, input_name)] = declarations[-1]
    restored = set()
    for node in root.iter():
        key = node.get("name")
        if not key:
            continue
        for child in list(node):
            if child.tag != "input":
                continue
            input_key = (key, child.get("name"))
            replacement = selected.get(input_key)
            if replacement is None:
                continue
            index = list(node).index(child)
            node.remove(child)
            node.insert(index, copy.deepcopy(replacement))
            restored.add(input_key)
    if restored != selected.keys():
        missing = sorted(selected.keys() - restored)
        raise mtlx.MaterialXGraphError(f"{source}: duplicate inputs absent from composed graph: {missing}")
    return records


def composed_material_document(stage: Usd.Stage, material: UsdShade.Material,
                               duplicate_inputs: str = "first") -> MaterialDocument:
    surface = _surface_for_material(stage, material)
    root = ET.Element("materialx", {"version": "1.39", "colorspace": "lin_rec709"})
    surface_name = surface.GetPrim().GetName()
    for prim in Usd.PrimRange(material.GetPrim()):
        if not prim.IsA(UsdShade.Shader):
            continue
        shader = UsdShade.Shader(prim)
        node = ET.SubElement(root, _category(str(shader.GetIdAttr().Get())), {
            "name": prim.GetName(), "type": _node_type(shader),
        })
        for inp in shader.GetInputs():
            _write_input(node, inp, material)
    output = ET.SubElement(root, "surfacematerial", {
        "name": material.GetPrim().GetName(), "type": "material",
    })
    ET.SubElement(output, "input", {
        "name": "surfaceshader", "type": "surfaceshader", "nodename": surface_name,
    })

    source = None
    for material_output in material.GetOutputs():
        for spec in material_output.GetAttr().GetPropertyStack():
            path = spec.layer.realPath if spec.layer is not None else ""
            if path and Path(path).suffix.lower() == ".mtlx":
                source = Path(path)
                break
        if source is not None:
            break
    if source is None:
        source = Path(stage.GetRootLayer().realPath).parent / f"{material.GetPrim().GetName()}.mtlx"
    duplicates = _apply_duplicate_input_policy(root, source, duplicate_inputs)
    return MaterialDocument(material.GetPrim().GetName(), root, source, duplicates)


def composed_material_documents(stage: Usd.Stage,
                                duplicate_inputs: str = "first") -> list[MaterialDocument]:
    result = []
    for prim in stage.Traverse():
        if not prim.IsA(UsdShade.Material):
            continue
        material = UsdShade.Material(prim)
        surface = _surface_for_material(stage, material)
        if _is_openpbr(surface):
            result.append(composed_material_document(stage, material, duplicate_inputs))
    return result
