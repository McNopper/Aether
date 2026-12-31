"""Verify an unbound Blender mesh receives the explicit OpenPBR default library."""
import json
import sys
import tempfile
import tomllib
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_to_aether as b2a

b2a.register()
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add()
with tempfile.TemporaryDirectory() as temp:
    output = Path(temp) / "default.scene.toml"
    result = bpy.ops.export.aether_scene(
        filepath=str(output), include_camera=False, include_lights=False,
        material_libraries="", render_reference="preview", tonemap_reference="hable",
    )
    assert result == {"FINISHED"}
    scene = tomllib.loads(output.read_text())
    node = next(node for node in scene["node"] if node.get("mesh") == "Cube")
    assert node["material"] == "openpbr_default"
    assert scene["material_libraries"] == ["openpbr_default.materials.toml"]
    library = tomllib.loads((output.parent / "openpbr_default.materials.toml").read_text())
    assert library["model"] == "openpbr"
    assert library["openpbr_default"]["base_color"] == [0.8, 0.8, 0.8]
    # OpenPBR defaults in OpenPBR units, stored verbatim: 1 cm and 0.5 um.
    assert library["openpbr_default"]["subsurface_radius"] == 1.0
    assert library["openpbr_default"]["thin_film_thickness"] == 0.5
    # No material slot on the mesh: nothing was looked at, so there is no materials report.
    assert not (output.parent / "default.scene.materials.report.json").exists()

    # Mixed valid/empty face assignments must retain both materials and restore the source.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    obj = bpy.context.object
    material_a = bpy.data.materials.new("A")
    obj.data.materials.append(material_a)
    obj.data.materials.append(None)
    for index, polygon in enumerate(obj.data.polygons):
        polygon.material_index = 0 if index < 3 else 1
    original_indices = [polygon.material_index for polygon in obj.data.polygons]
    mixed_output = Path(temp) / "mixed.scene.toml"
    result = bpy.ops.export.aether_scene(
        filepath=str(mixed_output), include_camera=False, include_lights=False,
        material_libraries="", render_reference="preview", tonemap_reference="hable",
    )
    assert result == {"FINISHED"}
    mixed_scene = tomllib.loads(mixed_output.read_text())
    mixed_node = next(node for node in mixed_scene["node"] if node.get("mesh") == "Cube")
    assert mixed_node["material"] == "A"
    assert mixed_node["materials"] == {"A": "A", "openpbr_default": "openpbr_default"}
    mixed_obj = (mixed_output.parent / "Cube.obj").read_text()
    assert "usemtl A" in mixed_obj and "usemtl openpbr_default" in mixed_obj
    assert len(obj.data.materials) == 2 and obj.data.materials[1] is None
    assert [polygon.material_index for polygon in obj.data.polygons] == original_indices
    assert (mixed_output.parent / "openpbr_default.materials.toml").exists()
    # The report names the one material a face uses and why it is not in a library: a new Blender
    # material's surface is the Principled BSDF, not the OpenPBR node.
    report = json.loads((mixed_output.parent / "mixed.scene.materials.report.json").read_text(encoding="utf-8"))
    assert [(entry["name"], entry["status"]) for entry in report["materials"]] == [("A", "skipped-non-openpbr")], report
    assert report["library"] is None
print("blender_to_aether default and mixed materials: passed")
