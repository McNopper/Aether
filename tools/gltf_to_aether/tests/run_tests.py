"""Standalone glTF -> IR tests; no third-party packages required."""

from __future__ import annotations

import json
import math
import struct
import sys
import tempfile
import tomllib
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOOLS))

from scene_to_aether import ConversionError, bind_default_material, write_scene  # noqa: E402
from gltf_to_aether import import_gltf, main as gltf_main  # noqa: E402
from scene_to_aether.defaults import write_default_openpbr  # noqa: E402


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def make_fixture(path: Path, hierarchy_shear: bool = False) -> None:
    positions = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
    normals = [(0, 0, 1)] * 4
    uvs = [(0, 0), (1, 0), (1, 1), (0, 1)]
    indices = [0, 1, 2, 0, 2, 3]
    binary = bytearray()
    views = []
    accessors = []

    def add(values, type_name, component):
        while len(binary) % 4:
            binary.append(0)
        offset = len(binary)
        if component == 5126:
            for value in values:
                binary.extend(struct.pack("<" + "f" * len(value), *value))
        else:
            binary.extend(struct.pack("<" + "H" * len(values), *values))
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(binary) - offset})
        accessor = {"bufferView": len(views) - 1, "componentType": component,
                    "count": len(values), "type": type_name}
        accessors.append(accessor)
        return len(accessors) - 1

    position = add(positions, "VEC3", 5126)
    normal = add(normals, "VEC3", 5126)
    uv = add(uvs, "VEC2", 5126)
    index = add(indices, "SCALAR", 5123)
    primitive = {"attributes": {"POSITION": position, "NORMAL": normal, "TEXCOORD_0": uv},
                 "indices": index, "material": 0}
    unbound = {"attributes": {"POSITION": position, "NORMAL": normal, "TEXCOORD_0": uv},
               "indices": index}
    document = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": views, "accessors": accessors,
        "materials": [{"name": "gltf_slot", "pbrMetallicRoughness": {
            "baseColorFactor": [0.1, 0.2, 0.3, 1.0], "metallicFactor": 0.9,
        }}],
        "meshes": [{"name": "Quad", "primitives": [primitive]},
                   {"name": "Unbound", "primitives": [unbound]}],
        "nodes": [{"name": "QuadNode", "mesh": 0}, {"name": "UnboundNode", "mesh": 1},
                  {"name": "CameraNode", "camera": 0, "translation": [0, 0, 2]},
                  {"name": "LightNode", "translation": [0, 0, 1],
                   "extensions": {"KHR_lights_punctual": {"light": 0}}}],
        "scenes": [{"nodes": [0, 1, 2, 3]}], "scene": 0,
        "cameras": [{"name": "Camera", "type": "perspective", "perspective": {"yfov": 0.5}}],
        "extensions": {"KHR_lights_punctual": {"lights": [{
            "name": "Point", "type": "point", "intensity": 7.0,
            "color": [1.0, 0.8, 0.6], "range": 4.0,
        }]}},
    }
    if hierarchy_shear:
        document["nodes"][0]["rotation"] = [0.0, 0.0, math.sqrt(0.5), math.sqrt(0.5)]
        document["nodes"].append({"name": "ScaledRoot", "scale": [2.0, 1.0, 1.0], "children": [0]})
        document["scenes"][0]["nodes"] = [4, 2, 3]
    text = json.dumps(document).encode()
    while len(text) % 4:
        text += b" "
    while len(binary) % 4:
        binary.append(0)
    glb = bytearray(struct.pack("<III", 0x46546C67, 2, 0))
    glb.extend(struct.pack("<II", len(text), 0x4E4F534A))
    glb.extend(text)
    glb.extend(struct.pack("<II", len(binary), 0x004E4942))
    glb.extend(binary)
    struct.pack_into("<I", glb, 8, len(glb))
    path.write_bytes(glb)


def main() -> int:
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        source = root / "fixture.glb"
        make_fixture(source)
        scene = import_gltf(source, camera="Camera", material_map={"gltf_slot": "ExternalOpenPBR"})
        expect(len(scene.meshes) == 2, "two meshes")
        expect(scene.meshes[0].positions[2] == (1.0, 1.0, 0.0), "accessor positions")
        expect(scene.meshes[0].texcoords[3] == (0.0, 1.0), "glTF UV orientation preserved")
        expect(len(scene.meshes[0].faces) == 2, "triangles")
        expect(scene.meshes[0].faces[0].material == "ExternalOpenPBR", "explicit slot mapping")
        expect(scene.camera.translate == (0.0, 0.0, 2.0), "camera world position")
        expect(scene.camera.vertical_field_of_view > 28.647 and scene.camera.vertical_field_of_view < 28.648,
               "camera yfov radians to degrees")
        expect(scene.lights[0].intensity == 7.0 and scene.lights[0].unit == "candela", "KHR light units")
        expect(scene.lights[0].range == 4.0, "KHR range")
        expect(bind_default_material(scene), "unbound mesh uses default")
        expect(scene.meshes[1].faces[0].material == "openpbr_default", "default face binding")
        write_default_openpbr(root / "openpbr_default.materials.toml")
        output = root / "fixture.scene.toml"
        write_scene(scene, output)
        text = output.read_text()
        expect("pbrMetallicRoughness" not in text and "metallicFactor" not in text,
               "no glTF PBR conversion")
        expect("openpbr_default.materials.toml" in text, "default library reference")
        material = tomllib.loads((root / "openpbr_default.materials.toml").read_text())
        expect(material["openpbr_default"]["base_color"] == [0.8, 0.8, 0.8], "default base color")
        expect(material["openpbr_default"]["subsurface_radius"] == 1.0, "default radius: OpenPBR's 1 cm, stored verbatim")
        expect(material["openpbr_default"]["thin_film_thickness"] == 0.5, "default thin film: OpenPBR's 0.5 um, stored verbatim")
        expect("base_metalness" not in material["openpbr_default"] or
               material["openpbr_default"]["base_metalness"] == 0.0, "default metalness")
        cli_output = root / "cli.scene.toml"
        result = gltf_main([str(source), str(cli_output), "--camera", "Camera",
                            "--material-map", "gltf_slot=ExternalOpenPBR"])
        expect(result == 0 and cli_output.exists(), "CLI writes the shared scene output")
        cli_document = tomllib.loads(cli_output.read_text())
        expect("render" not in cli_document or "reference" not in cli_document["render"],
               "no malformed default preset reference")
        cli_material_output = root / "cli_materials.scene.toml"
        result = gltf_main([str(source), str(cli_material_output), "--camera", "Camera",
                            "--material-map", "gltf_slot=ExternalOpenPBR", "--convert-materials"])
        expect(result == 0, "CLI shared material conversion")
        generated_library = root / "cli_materials.materials.toml"
        expect(generated_library.is_file(), "CLI material library output")
        generated = tomllib.loads(generated_library.read_text())
        expect(generated["ExternalOpenPBR"]["base_color"] == [0.1, 0.2, 0.3],
               "CLI exact baseColorFactor mapping")
        expect(generated["ExternalOpenPBR"]["base_metalness"] == 0.9,
               "CLI exact metallicFactor mapping")
        expect((root / "cli_materials.materials.report.json").is_file(),
               "CLI approximation report")
        conversion_report = json.loads((root / "cli_materials.scene.conversion.json").read_text())
        expect(conversion_report["materials_converted"] == 1, "CLI conversion report count")
        # --convert-materials into a directory that does not exist yet: the library is the
        # first write, so the directory is created before it and not by write_scene later.
        nested = root / "nested" / "deeper"
        expect(not nested.exists(), "nested output directory does not exist yet")
        nested_output = nested / "cli_nested.scene.toml"
        result = gltf_main([str(source), str(nested_output), "--camera", "Camera", "--convert-materials"])
        expect(result == 0, "CLI converts materials into a directory that does not exist yet")
        expect(nested_output.is_file(), "nested scene output")
        expect((nested / "cli_nested.materials.toml").is_file(), "nested material library output")
        hierarchy_source = root / "hierarchy.glb"
        make_fixture(hierarchy_source, hierarchy_shear=True)
        try:
            import_gltf(hierarchy_source, camera="Camera")
        except ConversionError as error:
            expect("shear" in str(error) or "non-TRS" in str(error), "hierarchy-induced shear rejection")
        else:
            raise AssertionError("glTF hierarchy-induced shear was accepted")
    print("gltf_to_aether: 30 checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
