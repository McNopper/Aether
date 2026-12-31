"""Import glTF 2.0 scenes into the shared Aether IR and writer; with --convert-materials every glTF material becomes a best-approximation OpenPBR Surface 1.1.2 material."""

from __future__ import annotations

import argparse
import base64
import json
import math
import struct
from pathlib import Path
from urllib.parse import unquote

from scene_to_aether import Camera, ConversionError, Face, Light, Mesh, Node, Scene, write_scene
from scene_to_aether.defaults import bind_default_material, write_default_openpbr
from scene_to_aether.format import unique_name
from scene_to_aether.geometry import generate_normals
from scene_to_aether.transform import (
    assert_same_matrix,
    compose_trs,
    matrix_to_trs,
    multiply,
    normalize_quaternion,
    trs_matrix,
)

_COMPONENTS = {
    "SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4,
    "MAT2": 4, "MAT3": 9, "MAT4": 16,
}
_FORMATS = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
_IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


class GltfDocument:
    def __init__(self, source: Path) -> None:
        self.source = Path(source)
        self.binary = None
        if self.source.suffix.lower() == ".glb":
            data = self.source.read_bytes()
            if len(data) < 20 or data[:4] != b"glTF":
                raise ConversionError(f"{source}: invalid GLB header")
            version, length = struct.unpack_from("<II", data, 4)
            if version != 2 or length != len(data):
                raise ConversionError(f"{source}: unsupported/corrupt GLB header")
            offset = 12
            document = None
            while offset < len(data):
                size, kind = struct.unpack_from("<II", data, offset)
                offset += 8
                chunk = data[offset:offset + size]
                if len(chunk) != size:
                    raise ConversionError(f"{source}: truncated GLB chunk")
                offset += size
                if kind == 0x4E4F534A:
                    document = json.loads(chunk.decode("utf-8"))
                elif kind == 0x004E4942:
                    self.binary = chunk
            if document is None:
                raise ConversionError(f"{source}: GLB has no JSON chunk")
            self.root = document
        else:
            self.root = json.loads(self.source.read_text(encoding="utf-8"))
        if self.root.get("asset", {}).get("version") != "2.0":
            raise ConversionError(f"{source}: only glTF 2.0 is supported")
        self.buffers = [self._buffer(entry) for entry in self.root.get("buffers", [])]

    def _buffer(self, entry: dict) -> bytes:
        uri = entry.get("uri")
        if uri is None:
            if self.binary is None:
                raise ConversionError("buffer without URI requires a GLB BIN chunk")
            data = self.binary
        elif uri.startswith("data:"):
            try:
                data = base64.b64decode(uri.split(",", 1)[1], validate=True)
            except (ValueError, IndexError) as error:
                raise ConversionError("invalid base64 glTF buffer") from error
        else:
            data = (self.source.parent / unquote(uri)).read_bytes()
        expected = int(entry.get("byteLength", 0))
        if len(data) < expected:
            raise ConversionError(f"buffer is shorter than its declared {expected} bytes")
        return data

    def accessor(self, index: int) -> list[tuple[float, ...]]:
        accessors = self.root.get("accessors", [])
        if index < 0 or index >= len(accessors):
            raise ConversionError(f"accessor index {index} is out of range")
        accessor = accessors[index]
        if "sparse" in accessor:
            raise ConversionError(f"accessor {index}: sparse accessors are not supported")
        if "bufferView" not in accessor:
            count = int(accessor.get("count", 0))
            components = _COMPONENTS.get(accessor.get("type"), 0)
            return [(0.0,) * components for _ in range(count)]
        view = self.root.get("bufferViews", [])[accessor["bufferView"]]
        component = int(accessor["componentType"])
        if component not in _FORMATS:
            raise ConversionError(f"accessor {index}: componentType {component} is unsupported")
        components = _COMPONENTS.get(accessor.get("type"))
        if components is None:
            raise ConversionError(f"accessor {index}: unknown type {accessor.get('type')}")
        code = _FORMATS[component]
        size = struct.calcsize("<" + code * components)
        stride = int(view.get("byteStride", size))
        if stride < size:
            raise ConversionError(f"accessor {index}: byteStride is smaller than one element")
        data = self.buffers[int(view["buffer"])]
        base = int(view.get("byteOffset", 0)) + int(accessor.get("byteOffset", 0))
        count = int(accessor["count"])
        view_end = int(view.get("byteOffset", 0)) + int(view["byteLength"])
        if count and base + (count - 1) * stride + size > view_end:
            raise ConversionError(f"accessor {index}: elements exceed its bufferView")
        if view_end > len(data):
            raise ConversionError(f"accessor {index}: bufferView exceeds its buffer")
        result = []
        for element in range(count):
            values = struct.unpack_from("<" + code * components, data, base + element * stride)
            if accessor.get("normalized") and component != 5126:
                if component in {5120, 5122}:
                    maximum = float((1 << (struct.calcsize(code) * 8 - 1)) - 1)
                    values = tuple(max(float(v) / maximum, -1.0) for v in values)
                else:
                    maximum = float((1 << (struct.calcsize(code) * 8)) - 1)
                    values = tuple(float(v) / maximum for v in values)
            result.append(tuple(float(v) for v in values))
        return result


def _local_matrix(node: dict) -> list[float]:
    if "matrix" in node:
        if any(key in node for key in ("translation", "rotation", "scale")):
            raise ConversionError("glTF node mixes matrix and TRS properties")
        values = [float(v) for v in node["matrix"]]
        if len(values) != 16:
            raise ConversionError("glTF node matrix must have sixteen values")
        # glTF stores column-major matrices; the shared helpers use row-major.
        return [values[column * 4 + row] for row in range(4) for column in range(4)]
    return trs_matrix(node.get("translation", [0.0, 0.0, 0.0]),
                      node.get("rotation", [0.0, 0.0, 0.0, 1.0]),
                      node.get("scale", [1.0, 1.0, 1.0]))


def _node_trs(node: dict) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]]:
    if "matrix" in node:
        return matrix_to_trs(_local_matrix(node), "glTF node")
    translate = tuple(float(v) for v in node.get("translation", [0.0, 0.0, 0.0]))
    rotate = normalize_quaternion(node.get("rotation", [0.0, 0.0, 0.0, 1.0]))
    scale = tuple(float(v) for v in node.get("scale", [1.0, 1.0, 1.0]))
    if len(translate) != 3 or len(scale) != 3:
        raise ConversionError("glTF translation/scale must have three components")
    if any(value < 0.0 for value in scale):
        raise ConversionError("negative glTF scale needs a reversed-winding mesh variant")
    return translate, rotate, scale


def _mesh(document: GltfDocument, index: int, name: str, material_map: dict[str, str]) -> Mesh:
    source = document.root.get("meshes", [])[index]
    result = Mesh(name=name, positions=[], faces=[])
    for primitive in source.get("primitives", []):
        mode = int(primitive.get("mode", 4))
        if mode != 4:
            raise ConversionError(f"{name}: glTF primitive mode {mode} is not TRIANGLES")
        attributes = primitive.get("attributes", {})
        if "POSITION" not in attributes:
            raise ConversionError(f"{name}: primitive has no POSITION accessor")
        points = document.accessor(attributes["POSITION"])
        if any(len(point) != 3 for point in points):
            raise ConversionError(f"{name}: POSITION is not VEC3")
        normals = document.accessor(attributes["NORMAL"]) if "NORMAL" in attributes else []
        uvs = document.accessor(attributes["TEXCOORD_0"]) if "TEXCOORD_0" in attributes else []
        if normals and len(normals) != len(points):
            raise ConversionError(f"{name}: NORMAL count differs from POSITION")
        if uvs and len(uvs) != len(points):
            raise ConversionError(f"{name}: TEXCOORD_0 count differs from POSITION")
        if "indices" in primitive:
            raw_indices = document.accessor(primitive["indices"])
            indices = [int(value[0]) for value in raw_indices]
        else:
            indices = list(range(len(points)))
        if len(indices) % 3 or any(i < 0 or i >= len(points) for i in indices):
            raise ConversionError(f"{name}: invalid triangle indices")
        material_index = primitive.get("material")
        if material_index is None:
            material = ""
        else:
            materials = document.root.get("materials", [])
            material = materials[material_index].get("name") or f"material_{material_index}"
            material = material_map.get(material, material)
        point_offset = len(result.positions)
        normal_offset = len(result.normals)
        uv_offset = len(result.texcoords)
        result.positions.extend(tuple(point) for point in points)
        if normals:
            result.normals.extend(tuple(normal) for normal in normals)
        else:
            local_faces = [Face(tuple(indices[i:i + 3])) for i in range(0, len(indices), 3)]
            result.normals.extend(generate_normals(points, local_faces))
        # glTF UV v=0 is already the first image row, matching the Aether IR.
        result.texcoords.extend(tuple(uv) for uv in uvs)
        for corner in range(0, len(indices), 3):
            position_ids = tuple(point_offset + i for i in indices[corner:corner + 3])
            normal_ids = tuple(normal_offset + i for i in indices[corner:corner + 3])
            uv_ids = tuple(uv_offset + i for i in indices[corner:corner + 3]) if uvs else ()
            result.faces.append(Face(position_ids, uv_ids, normal_ids, material))
    return result


def import_gltf(
    source: Path,
    *,
    scene_index: int | None = None,
    camera: str | None = None,
    ev100: float = 0.0,
    exposure_compensation_ev: float | None = None,
    material_map: dict[str, str] | None = None,
    render: dict[str, object] | None = None,
    tonemap: dict[str, object] | None = None,
) -> Scene:
    document = GltfDocument(Path(source))
    scenes = document.root.get("scenes", [])
    if scene_index is None:
        scene_index = int(document.root.get("scene", 0))
    if scene_index < 0 or scene_index >= len(scenes):
        raise ConversionError(f"glTF scene index {scene_index} is out of range")
    scene = Scene(source=Path(source), generator="gltf_to_aether/1",
                  render=dict(render or {}), tonemap=dict(tonemap or {}))
    material_map = dict(material_map or {})
    mesh_names: dict[int, str] = {}
    used_meshes: set[str] = set()
    used_nodes: set[str] = set()
    camera_candidates = []
    light_nodes = []
    visited = set()
    nodes = document.root.get("nodes", [])

    def visit(index: int, parent: str, parent_world: list[float], parent_aether) -> None:
        if index in visited:
            raise ConversionError(f"glTF node {index} is shared or cyclic")
        visited.add(index)
        source_node = nodes[index]
        name = unique_name(source_node.get("name") or f"node_{index}", used_nodes)
        local = _local_matrix(source_node)
        world = multiply(parent_world, local)
        translate, rotate, scale = _node_trs(source_node)
        aether = compose_trs(parent_aether, translate, rotate, scale)
        node = Node(name, parent=parent, translate=translate, rotate=rotate, scale=scale)
        if "mesh" in source_node:
            mesh_index = int(source_node["mesh"])
            if mesh_index not in mesh_names:
                mesh_name = unique_name(
                    document.root["meshes"][mesh_index].get("name") or f"mesh_{mesh_index}", used_meshes
                )
                mesh_names[mesh_index] = mesh_name
                scene.meshes.append(_mesh(document, mesh_index, mesh_name, material_map))
            node.mesh = mesh_names[mesh_index]
            # Compare the actual Aether hierarchy result, not merely matrix decomposability.
            assert_same_matrix(world, aether, f"glTF mesh node {name}")
            # Find the actual mesh when several nodes share it.
            mesh = next(mesh for mesh in scene.meshes if mesh.name == node.mesh)
            materials = sorted({face.material for face in mesh.faces if face.material})
            if len(materials) == 1:
                node.material = materials[0]
        scene.nodes.append(node)
        if "camera" in source_node:
            camera_candidates.append((index, int(source_node["camera"]), world))
        extension = source_node.get("extensions", {}).get("KHR_lights_punctual")
        if extension is not None:
            light_nodes.append((index, int(extension["light"]), world))
        for child in source_node.get("children", []):
            visit(int(child), name, world, aether)

    identity_trs = ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0))
    for root in scenes[scene_index].get("nodes", []):
        visit(int(root), "", _IDENTITY, identity_trs)

    matches = []
    for node_index, camera_index, world in camera_candidates:
        source_camera = document.root.get("cameras", [])[camera_index]
        names = {str(node_index), str(camera_index), nodes[node_index].get("name", ""),
                 source_camera.get("name", "")}
        if camera is None or camera in names:
            matches.append((camera_index, world))
    if len(matches) != 1:
        raise ConversionError(
            f"select exactly one glTF camera with --camera; found {len(matches)} of {len(camera_candidates)}"
        )
    camera_index, world = matches[0]
    source_camera = document.root.get("cameras", [])[camera_index]
    if source_camera.get("type") != "perspective":
        raise ConversionError("only perspective glTF cameras are supported")
    perspective = source_camera.get("perspective", {})
    yfov = float(perspective.get("yfov", 0.0))
    if not 0.0 < yfov < math.pi:
        raise ConversionError("glTF camera yfov must be between 0 and pi")
    translate, rotate, _ = matrix_to_trs(world, "glTF camera world")
    scene.camera = Camera(translate, rotate, math.degrees(yfov), ev100,
                          exposure_compensation_ev)

    light_definitions = document.root.get("extensions", {}).get("KHR_lights_punctual", {}).get("lights", [])
    for node_index, light_index, world in light_nodes:
        source_light = light_definitions[light_index]
        kind = source_light.get("type")
        if kind not in {"point", "spot", "directional"}:
            raise ConversionError(f"unsupported glTF light type {kind}")
        intensity = float(source_light.get("intensity", 1.0))
        if intensity == 0.0:
            continue
        if not math.isfinite(intensity) or intensity < 0.0:
            raise ConversionError("glTF light intensity must be finite and non-negative")
        color = tuple(float(v) for v in source_light.get("color", [1.0, 1.0, 1.0]))
        if len(color) != 3 or any(not math.isfinite(v) or v < 0.0 for v in color):
            raise ConversionError("glTF light color must be three non-negative finite components")
        translate, rotate, _ = matrix_to_trs(world, "glTF light world")
        light = Light(name=source_light.get("name") or nodes[node_index].get("name") or f"light_{light_index}",
                      type=kind, translate=translate, rotate=rotate, color=color,
                      intensity=intensity, unit="lux" if kind == "directional" else "candela",
                      range=float(source_light["range"]) if "range" in source_light else None)
        if kind == "spot":
            spot = source_light.get("spot", {})
            light.inner_angle = math.degrees(float(spot.get("innerConeAngle", 0.0)))
            light.outer_angle = math.degrees(float(spot.get("outerConeAngle", math.pi / 4.0)))
        scene.lights.append(light)
    return scene


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--scene", type=int, dest="scene_index")
    parser.add_argument("--camera", help="Camera/node name or index")
    parser.add_argument("--ev100", type=float, default=0.0)
    parser.add_argument("--exposure-compensation-ev", type=float)
    parser.add_argument("--material-map", action="append", default=[],
                        help="Rename a glTF material slot to an external OpenPBR name: source=target")
    parser.add_argument("--material-library", action="append", default=[])
    parser.add_argument("--convert-materials", action="store_true",
                        help="Generate best-approximation OpenPBR 1.1.2 materials and an approximation report")
    parser.add_argument("--prefer-dds", action="store_true",
                        help="Prefer an existing same-stem DDS fallback for referenced images")
    parser.add_argument("--render-reference", default="")
    parser.add_argument("--tonemap-reference", default="")
    parser.add_argument("--tonemapper", choices=["aces", "agx", "reinhard", "hable"])
    parser.add_argument("--spp", type=int)
    parser.add_argument("--depth", type=int)
    parser.add_argument("--working-color-space", choices=["lin_rec709_scene", "lin_rec2020_scene"])
    parser.add_argument("--environment-map")
    parser.add_argument("--environment-unit-nits", type=float)
    parser.add_argument("--force", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.output.exists() and not args.force:
        print(f"ERROR: output exists (use --force): {args.output}")
        return 1
    mapping = {}
    for entry in args.material_map:
        if "=" not in entry:
            print(f"ERROR: --material-map needs source=target: {entry}")
            return 1
        source, target = entry.split("=", 1)
        mapping[source] = target
    render = {"reference": args.render_reference} if args.render_reference else {}
    for key, value in (("samples_per_pixel", args.spp), ("max_depth", args.depth),
                       ("working_color_space", args.working_color_space),
                       ("environment_map", args.environment_map),
                       ("environment_unit_nits", args.environment_unit_nits)):
        if value is not None:
            render[key] = value
    tonemap = ({"reference": args.tonemap_reference} if args.tonemap_reference else
               {"tonemapper": args.tonemapper} if args.tonemapper else {})
    try:
        converted_material_count = 0
        scene = import_gltf(args.input, scene_index=args.scene_index, camera=args.camera,
                            ev100=args.ev100,
                            exposure_compensation_ev=args.exposure_compensation_ev,
                            material_map=mapping, render=render,
                            tonemap=tonemap)
        if args.convert_materials:
            if __package__:
                from .materials import convert_material, write_material_library
            else:
                from materials import convert_material, write_material_library
            document = GltfDocument(args.input)
            conversions = [convert_material(document.root, args.input, index, args.output.parent,
                                            prefer_dds=args.prefer_dds)
                           for index in range(len(document.root.get("materials", [])))]
            for conversion in conversions:
                conversion.source_name = mapping.get(conversion.source_name, conversion.source_name)
            stem = args.output.name[:-len(".scene.toml")] if args.output.name.endswith(".scene.toml") else args.output.stem
            material_output = args.output.with_name(stem + ".materials.toml")
            if material_output.exists():
                raise ConversionError(f"Material output exists: {material_output}")
            write_material_library(conversions, material_output)
            converted_material_count = len(conversions)
            scene.material_libraries.append(material_output.name)
        scene.material_libraries.extend(args.material_library)
        if bind_default_material(scene):
            write_default_openpbr(args.output.parent / "openpbr_default.materials.toml")
        written = write_scene(scene, args.output)
        report = {"generator": "gltf_to_aether/1", "source": str(args.input),
                  "meshes": len(scene.meshes), "nodes": len(scene.nodes), "lights": len(scene.lights),
                  "materials_converted": converted_material_count,
                  "material_libraries": scene.material_libraries,
                  "written": [str(path) for path in written]}
        report_path = args.output.with_suffix(".conversion.json")
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({key: value for key, value in report.items() if key != "written"}, indent=2))
        print(f"Wrote {len(written)} file(s); report: {report_path}")
        return 0
    except (ConversionError, OSError, ValueError, KeyError, IndexError) as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
