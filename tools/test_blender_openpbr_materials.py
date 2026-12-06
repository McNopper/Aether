"""Blender's OpenPBR Surface node and Aether's OpenPBR materials, both ways (Blender 5.4 or newer).

Run headless from the repository root:

    blender --background --factory-startup --python-exit-code 1 --python tools/test_blender_openpbr_materials.py

Checks:
  * the node is the OpenPBR Surface 1.1.2 parameter table (names, kinds, numeric defaults, the
    socket class of the three lengths);
  * a parameter table built with the node (`build_node`) and exported again
    (`material_parameters`) is the same table: values in OpenPBR's units, map keys, colour spaces;
  * a length is the same physical length in a metre scene and in a centimetre scene;
  * what is not exact is refused with a message that names the node - never approximated.
"""
from __future__ import annotations

import math
import sys
import tempfile
import tomllib
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_to_aether import openpbr_materials as adapter
from scene_to_aether import openpbr
from scene_to_aether.format import ConversionError

CHECKS = 0


def check(condition: object, message: str) -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        raise AssertionError(message)


# ---- the node is the specification's table -----------------------------------------------

KIND_OF_CLASS = {
    "NodeSocketFloatFactor": openpbr.FLOAT,
    "NodeSocketFloat": openpbr.FLOAT,
    "NodeSocketFloatDistance": openpbr.FLOAT,
    "NodeSocketFloatWavelengthUm": openpbr.FLOAT,
    "NodeSocketColor": openpbr.COLOR3,
    "NodeSocketBool": openpbr.BOOLEAN,
    "NodeSocketVector": openpbr.VECTOR3,
}
LENGTH_CLASS = {
    "transmission_depth": adapter.DISTANCE_SOCKET,
    "subsurface_radius": adapter.DISTANCE_SOCKET,
    "thin_film_thickness": adapter.WAVELENGTH_UM_SOCKET,
}

tree = bpy.data.node_groups.new("probe", "ShaderNodeTree")
node = tree.nodes.new(adapter.SURFACE_NODE)
seen = set()
for socket in node.inputs:
    if socket.is_unavailable:
        continue
    key = adapter.socket_key(socket)
    seen.add(key)
    spec = openpbr.INPUTS.get(key)
    check(spec is not None, f"{key}: a socket OpenPBR 1.1.2 does not define")
    check(KIND_OF_CLASS.get(socket.bl_idname) == spec.kind, f"{key}: socket class {socket.bl_idname} is not a {spec.kind}")
    check(adapter.socket_name(key) == socket.identifier, f"{key}: socket_name gives {adapter.socket_name(key)!r}, the node names it {socket.identifier!r}")
    value = socket.default_value
    if spec.kind == openpbr.BOOLEAN:
        same = bool(value) == spec.default
    elif spec.kind in (openpbr.COLOR3, openpbr.VECTOR3):
        want = tuple(float(v) for v in (spec.default or (0.0, 0.0, 0.0)))  # Blender keeps float32
        same = all(math.isclose(float(a), b, rel_tol=1.0e-6, abs_tol=1.0e-6) for a, b in zip(value[:3], want))
    else:
        same = math.isclose(float(value), float(spec.default), rel_tol=1.0e-6, abs_tol=1.0e-6)
    check(same, f"{key}: node default {value!r} is not the specification default {spec.default!r}")
    if key in LENGTH_CLASS:
        check(socket.bl_idname == LENGTH_CLASS[key], f"{key}: measured with {socket.bl_idname}, expected {LENGTH_CLASS[key]}")
check(seen == set(openpbr.INPUTS), f"OpenPBR inputs without a socket: {sorted(set(openpbr.INPUTS) - seen)}")
print(f"node table: {len(seen)} sockets are the {len(openpbr.INPUTS)} OpenPBR inputs")

# ---- helpers ---------------------------------------------------------------------------------

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene


def write_image(temp: Path, name: str) -> Path:
    path = temp / f"{name}.png"
    image = bpy.data.images.new(name, 4, 4, alpha=True)
    image.pixels = [0.5, 0.25, 0.75, 1.0] * 16
    image.filepath_raw = str(path)
    image.file_format = "PNG"
    image.save()
    bpy.data.images.remove(image)
    return path


def new_material(name: str):
    material = bpy.data.materials.new(name)
    material.node_tree.nodes.clear()
    output = material.node_tree.nodes.new("ShaderNodeOutputMaterial")
    output.is_active_output = True
    return material, output


def build(name: str, params: dict, base_dir: Path, scale_length: float = 1.0, flip_v: bool = False):
    material, output = new_material(name)
    surface = adapter.build_node(material.node_tree, params, base_dir, scale_length=scale_length, flip_v=flip_v)
    material.node_tree.links.new(surface.outputs["BSDF"], output.inputs["Surface"])
    return material


def surface_socket(material_name: str, identifier: str):
    node = next(node for node in bpy.data.materials[material_name].node_tree.nodes if node.bl_idname == adapter.SURFACE_NODE)
    return node.inputs[identifier].default_value


def refused(message: str, *fragments: str) -> None:
    for fragment in fragments:
        check(fragment in message, f"the refusal {message!r} does not name {fragment!r}")


def same_value(key: str, got: object, want: object) -> bool:
    if isinstance(want, list):
        return isinstance(got, list) and len(got) == len(want) and all(
            math.isclose(float(a), float(b), rel_tol=1.0e-6, abs_tol=1.0e-6) for a, b in zip(got, want))
    if isinstance(want, bool):
        return got is want
    if isinstance(want, (int, float)):
        return math.isclose(float(got), float(want), rel_tol=1.0e-6, abs_tol=1.0e-6)
    return got == want


with tempfile.TemporaryDirectory() as temp_dir:
    temp = Path(temp_dir)
    images = temp / "images"
    images.mkdir()
    for name in ("albedo", "orm", "normal", "opacity", "coat", "emit", "tint"):
        write_image(images, name)

    VALUES = {
        "base_weight": 1.0,
        "base_metalness": 0.0,
        "base_diffuse_roughness": 0.25,
        "specular_weight": 1.0,
        "specular_color": [1.0, 1.0, 1.0],
        "specular_roughness_anisotropy": 0.4,
        "specular_ior": 1.45,
        "transmission_weight": 0.5,
        "transmission_color": [0.9, 0.8, 0.7],
        "transmission_depth": 2.0,  # centimetres
        "transmission_scatter": [0.1, 0.2, 0.3],
        "transmission_scatter_anisotropy": 0.2,
        "transmission_dispersion_scale": 0.1,
        "transmission_dispersion_abbe_number": 30.0,
        "subsurface_weight": 0.3,
        "subsurface_color": [0.8, 0.6, 0.5],
        "subsurface_radius": 1.5,  # centimetres
        "subsurface_radius_scale": [1.0, 0.5, 0.25],
        "subsurface_scatter_anisotropy": -0.2,
        "coat_color": [1.0, 0.9, 0.8],
        "coat_roughness": 0.1,
        "coat_roughness_anisotropy": 0.0,
        "coat_ior": 1.5,
        "coat_darkening": 0.8,
        "fuzz_weight": 0.15,
        "fuzz_color": [0.9, 0.9, 0.9],
        "fuzz_roughness": 0.6,
        "thin_film_weight": 0.5,
        "thin_film_thickness": 0.35,  # micrometres
        "thin_film_ior": 1.38,
        "emission_luminance": 1.806468,
        "emission_color": [1.0, 0.8, 0.6],
        "geometry_thin_walled": False,
        "geometry_coat_tangent": [1.0, 0.0, 0.0],
    }
    MAPS = {
        "map_base_color": "albedo.png",
        "map_orm": "orm.png",
        "map_geometry_normal": "normal.png",
        "map_geometry_opacity": "opacity.png",
        "map_coat_weight": "coat.png",
        "map_emission_luminance": "emit.png",
        "map_transmission_color": "tint.png",
    }
    params = dict(VALUES, **MAPS, map_base_color_colorspace="srgb_rec709_scene", map_transmission_color_colorspace="srgb_rec709_scene")

    # ---- round trip: Aether -> Blender -> Aether is the same table --------------------------
    exported = adapter.material_parameters(build("Round", params, images), scene)
    # Values a bound map replaces are not exported as values; the luminance stays as the scale.
    linked = {"base_metalness", "transmission_color"}
    expected = {key: value for key, value in VALUES.items() if key not in linked}
    expected_keys = set(expected) | set(MAPS) | {f"{key}_colorspace" for key in MAPS}
    check(set(exported) == expected_keys, f"exported keys differ: {sorted(set(exported) ^ expected_keys)}")
    for key, value in expected.items():
        check(same_value(key, exported.get(key), value), f"{key}: exported {exported.get(key)!r}, expected {value!r}")
    for key, filename in MAPS.items():
        check(Path(exported[key]) == images / filename, f"{key}: exported {exported[key]!r}, expected {images / filename}")
        colourspace = exported.get(f"{key}_colorspace", "data")
        check(colourspace == ("srgb_rec709_scene" if key in ("map_base_color", "map_transmission_color") else "data"),
              f"{key}_colorspace: {colourspace!r}")
    openpbr.validate_parameters(exported, "round trip")
    print(f"round trip: {len(exported)} keys are the table they were built from")

    # The default build flips V for a mesh imported from an Aether OBJ; on the way back that graph
    # is refused on purpose, because it selects other texture coordinates.
    try:
        adapter.material_parameters(build("Flipped", params, images, flip_v=True), scene)
        raise AssertionError("a V-flipped graph was exported, although it selects other coordinates")
    except ConversionError as error:
        refused(str(error), "ShaderNodeMapping")

    # ---- one physical length in a metre scene and in a centimetre scene ---------------------
    scene.unit_settings.scale_length = 1.0
    metre = adapter.material_parameters(build("Metre", {"transmission_depth": 2.0, "thin_film_thickness": 0.35, "subsurface_radius": 1.5}, images), scene)
    scene.unit_settings.scale_length = 0.01
    centimetre = adapter.material_parameters(build("Centimetre", {"transmission_depth": 2.0, "thin_film_thickness": 0.35, "subsurface_radius": 1.5}, images, scale_length=0.01), scene)
    socket_metre = surface_socket("Metre", "Transmission Depth")
    socket_centimetre = surface_socket("Centimetre", "Transmission Depth")
    check(math.isclose(socket_metre, 0.02, rel_tol=1.0e-6), f"a metre scene holds 2 cm as {socket_metre!r}")
    check(math.isclose(socket_centimetre, 2.0, rel_tol=1.0e-6), f"a centimetre scene holds 2 cm as {socket_centimetre!r}")
    for key in ("transmission_depth", "subsurface_radius", "thin_film_thickness"):
        check(math.isclose(metre[key], centimetre[key], rel_tol=1.0e-6), f"{key}: metre scene {metre[key]!r}, centimetre scene {centimetre[key]!r}")
    check(math.isclose(centimetre["transmission_depth"], 2.0, rel_tol=1.0e-6) and math.isclose(centimetre["subsurface_radius"], 1.5, rel_tol=1.0e-6)
          and math.isclose(centimetre["thin_film_thickness"], 0.35, rel_tol=1.0e-6), f"the lengths are not OpenPBR's: {centimetre}")
    scene.unit_settings.scale_length = 1.0
    print("lengths: 2 cm and 0.35 um are the same physical lengths in a metre scene and in a centimetre scene")

    # ---- what is not exact is refused, naming the node ---------------------------------------
    def graph(name: str):
        material, output = new_material(name)
        surface = material.node_tree.nodes.new(adapter.SURFACE_NODE)
        material.node_tree.links.new(surface.outputs["BSDF"], output.inputs["Surface"])
        image = material.node_tree.nodes.new("ShaderNodeTexImage")
        image.image = bpy.data.images.load(str(images / "orm.png"), check_existing=True)
        image.image.colorspace_settings.name = "Non-Color"
        return material, surface, image

    def refuses(material, *fragments: str, label: str) -> None:
        try:
            adapter.material_parameters(material, scene)
        except ConversionError as error:
            refused(str(error), *fragments)
            return
        raise AssertionError(f"{label}: exported, although it is not exact")

    material, surface, image = graph("Mapping")
    mapping = material.node_tree.nodes.new("ShaderNodeMapping")
    material.node_tree.links.new(mapping.outputs["Vector"], image.inputs["Vector"])
    material.node_tree.links.new(image.outputs["Color"], surface.inputs["Base Color"])
    refuses(material, "Mapping", "texture coordinates", label="a Mapping node")

    material, surface, image = graph("ColourIntoFloat")
    material.node_tree.links.new(image.outputs["Color"], surface.inputs["Specular Roughness"])
    refuses(material, "specular_roughness", "luminance", "red channel", label="a colour plugged into a float socket")

    material, surface, image = graph("GreenChannel")
    separate = material.node_tree.nodes.new("ShaderNodeSeparateColor")
    material.node_tree.links.new(image.outputs["Color"], separate.inputs["Color"])
    material.node_tree.links.new(separate.outputs["Green"], surface.inputs["Coat Weight"])
    refuses(material, "coat_weight", "Green", label="a channel other than red")

    material, surface, image = graph("MathNode")
    separate = material.node_tree.nodes.new("ShaderNodeSeparateColor")
    material.node_tree.links.new(image.outputs["Color"], separate.inputs["Color"])
    multiply = material.node_tree.nodes.new("ShaderNodeMath")
    multiply.operation = "MULTIPLY"
    multiply.inputs[1].default_value = 2.0
    material.node_tree.links.new(separate.outputs["Red"], multiply.inputs[0])
    material.node_tree.links.new(multiply.outputs[0], surface.inputs["Coat Weight"])
    refuses(material, "coat_weight", "ShaderNodeMath", "no OpenPBR equivalent", label="a math node on another input")

    material, surface, image = graph("NormalStrength")
    normal_map = material.node_tree.nodes.new("ShaderNodeNormalMap")
    normal_map.inputs["Strength"].default_value = 0.5
    material.node_tree.links.new(image.outputs["Color"], normal_map.inputs["Color"])
    material.node_tree.links.new(normal_map.outputs["Normal"], surface.inputs[adapter.socket_name("geometry_normal")])
    refuses(material, "geometry_normal", "Normal Map node", "strength", label="a normal-map strength other than 1")

    material, surface, image = graph("NotTexturable")
    separate = material.node_tree.nodes.new("ShaderNodeSeparateColor")
    material.node_tree.links.new(image.outputs["Color"], separate.inputs["Color"])
    material.node_tree.links.new(separate.outputs["Red"], surface.inputs["Coat IOR"])
    refuses(material, "coat_ior", "binds no texture", label="a map of an input Aether cannot texture")

    material, surface, image = graph("ImageIntoTangent")
    material.node_tree.links.new(image.outputs["Color"], surface.inputs[adapter.socket_name("geometry_tangent")])
    refuses(material, "geometry_tangent", "tangent socket", label="an image plugged into a tangent socket")

    material, surface, image = graph("OtherCoordinates")
    uv = material.node_tree.nodes.new("ShaderNodeUVMap")
    uv.uv_map = "second"
    material.node_tree.links.new(uv.outputs["UV"], image.inputs["Vector"])
    material.node_tree.links.new(image.outputs["Color"], surface.inputs["Base Color"])
    refuses(material, "ShaderNodeUVMap", "texture coordinates", label="a second UV layer")

    material, surface, image = graph("ConstantNode")
    rgb = material.node_tree.nodes.new("ShaderNodeRGB")
    material.node_tree.links.new(rgb.outputs["Color"], surface.inputs["Base Color"])
    refuses(material, "base_color", "ShaderNodeRGB", "no OpenPBR equivalent", label="a constant node")

    print("refusals: 9 graphs that are not exact are refused, each naming its node")

    # ---- a material whose surface is not the OpenPBR node is not exported ---------------------
    principled = bpy.data.materials.new("Principled")
    check(principled.node_tree is not None, "a new material has a node tree")
    check(adapter.material_parameters(principled, scene) is None, "a Principled surface must not be exported")
    try:
        adapter.build_node(bpy.data.node_groups.new("x", "ShaderNodeTree"), {"map_geometry_tangent": "t.png"}, images)
        raise AssertionError("a tangent map was built, although Blender's node cannot hold it")
    except ConversionError as error:
        refused(str(error), "map_geometry_tangent")
    print("scope: only the OpenPBR node is exported; a tangent map is refused in the other direction")

print(f"blender_to_aether OpenPBR materials: {CHECKS} checks passed")

# ---- through the exporter: the operator writes the library and the scene references it ---------
b2a = sys.modules.get("blender_to_aether")
if b2a is None:
    import blender_to_aether as b2a
b2a.register()
bpy.ops.wm.read_factory_settings(use_empty=True)
with tempfile.TemporaryDirectory() as temp_dir:
    temp = Path(temp_dir)
    source = temp / "source"
    source.mkdir()
    for name in ("albedo", "orm"):
        write_image(source, name)
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    cube.data.materials.append(build("Paint", {"base_color": [0.2, 0.4, 0.6], "map_base_color": "albedo.png", "map_base_color_colorspace": "srgb_rec709_scene", "map_orm": "orm.png"}, source))
    plain = bpy.data.materials.new("SuppliedElsewhere")
    cube.data.materials.append(plain)
    out = temp / "out"
    out.mkdir()
    result = bpy.ops.export.aether_scene(
        filepath=str(out / "cube.scene.toml"), include_camera=False, include_lights=False,
        material_libraries="hand.materials.toml", render_reference="preview", tonemap_reference="hable",
    )
    check(result == {"FINISHED"}, f"the export did not finish: {result}")
    scene_toml = tomllib.loads((out / "cube.scene.toml").read_text())
    check(scene_toml["material_libraries"] == ["cube.scene.materials.toml", "hand.materials.toml"],
          f"libraries: {scene_toml['material_libraries']}")
    library = tomllib.loads((out / "cube.scene.materials.toml").read_text())
    check(set(library) == {"model", "colorspace", "Paint"}, f"library tables: {sorted(library)}")
    check(library["model"] == "openpbr" and "base_color" not in library["Paint"] and math.isclose(library["Paint"]["specular_ior"], 1.5, abs_tol=1.0e-6),
          "the exported material: the map replaces the colour, the rest are the node's values")
    check(library["Paint"]["map_base_color"] == "textures/albedo.png" and library["Paint"]["map_base_color_colorspace"] == "srgb_rec709_scene",
          f"base colour map: {library['Paint'].get('map_base_color')!r}")
    check(library["Paint"]["map_orm"] == "textures/orm.png" and library["Paint"]["map_orm_colorspace"] == "data", "the ORM map")
    check((out / "textures" / "albedo.png").is_file() and (out / "textures" / "orm.png").is_file(), "textures were not copied")
    openpbr.validate_parameters(library["Paint"], "Paint")
    node = next(node for node in scene_toml["node"] if node.get("mesh"))
    check("Paint" in node.get("materials", {}).values() or node.get("material") == "Paint", f"the node does not use the material: {node}")

    # Switched off, or no OpenPBR material: nothing is written and nothing is referenced.
    result = bpy.ops.export.aether_scene(
        filepath=str(out / "off.scene.toml"), include_camera=False, include_lights=False,
        export_materials=False, render_reference="preview", tonemap_reference="hable",
    )
    check(result == {"FINISHED"} and not (out / "off.scene.materials.toml").exists(), "a library was written although the export was off")
    off = tomllib.loads((out / "off.scene.toml").read_text())
    check(off.get("material_libraries", []) == [], f"libraries referenced although the export was off: {off.get('material_libraries')}")

    # An inexact graph cancels the export before anything is written, and the refusal names the
    # material and the node.
    cube.data.materials.clear()
    cube.data.materials.append(build("Broken", {"map_base_color": "albedo.png"}, source, flip_v=True))
    try:
        bpy.ops.export.aether_scene(
            filepath=str(out / "broken.scene.toml"), include_camera=False, include_lights=False,
            render_reference="preview", tonemap_reference="hable",
        )
        raise AssertionError("the export finished although a graph is not exact")
    except RuntimeError as error:  # Blender hands an operator's ERROR report to the caller
        refused(str(error), "Broken", "ShaderNodeMapping", "no exact Aether equivalent")
    check(not (out / "broken.scene.toml").exists() and not (out / "broken.scene.materials.toml").exists(),
          "files were written although the export stopped")
    try:
        b2a._export_openpbr_materials([cube], bpy.context.scene, out / "broken.scene.toml")
        raise AssertionError("the helper exported an inexact graph")
    except ConversionError as error:
        refused(str(error), "Broken", "ShaderNodeMapping", "no exact Aether equivalent")

print(f"blender_to_aether OpenPBR materials through the exporter: {CHECKS} checks passed in total")
