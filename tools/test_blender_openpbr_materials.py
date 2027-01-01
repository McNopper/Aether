"""Blender's OpenPBR Surface node and Aether's OpenPBR materials, both ways (Blender 5.4 or newer).

Run headless from the repository root:

    blender --background --factory-startup --python-exit-code 1 --python tools/test_blender_openpbr_materials.py

Checks:
  * the node is the OpenPBR Surface 1.1.2 parameter table (names, kinds, numeric defaults, the
    socket class of the three lengths);
  * a parameter table built with the node (`build_node`) and exported again
    (`material_parameters`) is the same table: values in OpenPBR's units, map keys, colour spaces,
    and a map's sampling metadata (UV transform, wrap, filter);
  * a length is the same physical length in a metre scene and in a centimeter scene;
  * the texture transform in the engine's coordinates: for a grid of UV points, Blender's lookup
    (mathutils - Blender's own Euler and matrix code - as the oracle: scale, rotation about the view
    axis, translation) and Aether's formula on the V-flipped coordinate of the exported OBJ land on the
    same texel within 1e-6; the negative control (the rotation left unconverted) differs; the
    conversion is its own inverse; the fold of a Mapping node and the node's own texture mapping is the
    two stages, and a rotation before a non-uniform scale is refused;
  * how an Image Texture node samples its image is its map's sampling metadata (Aether README, Texture
    metadata), read from the node and exported through the operator: the node's own texture mapping and
    the Mapping nodes before it (constant, type Point, about the view axis; reroutes followed; a muted
    node is the identity) folded into `uv_scale` / `uv_rotation` / `uv_translation`; `extension` as
    `wrap_u` / `wrap_v`; `interpolation` Linear and Closest as `filter`; `projection` Box / Sphere /
    Tube from `Texture Coordinate.Object` as `box` / `sphere` / `tube`, exported exactly - Aether's
    projections are Blender's, and a Blender CPU render of a unit cube under each projection is the
    oracle the engine's shader function is tested against (Harmonia `tools/texture_coordinates_oracle.py`);
    the same projection shown again by `build_node` and read back; a UV Map node naming the UV
    layer the OBJ carries as the `uv` projection; the library, the report (`metadata` and
    `approximations` per texture) and the console (one line per approximation) agree, and the library
    is the shared writer's file byte for byte; a node at its defaults writes no metadata key, and a
    projection writes none and reports no approximation;
  * what is exported although it is not exact is said so: interpolation Cubic and Smart as
    `filter = linear`, each as an `approximations` entry in the report and a console line;
  * what is not exact is refused with a message that names the node and the setting - never
    approximated: a graph that is not one of the exact shapes; a transform that is not a
    scale-rotation-translation triple about the view axis (a rotation before a non-uniform scale, a
    Mapping node of another type, a linked or missing input, a rotation about X or Y), a transform
    together with a projection, the parts of a texture mapping Aether has no key for (vector type,
    projection, axes, clamp), a `projection_blend` other than Blender's default of 0, a vector from another coordinate system (another
    Texture Coordinate output, a Texture Coordinate bound to another object or reading the instancer's
    parent, a node that computes a vector, a UV Map node naming a layer the export does not carry),
    `color_mapping`, an image layer or pass, a Normal Map node that names a UV layer, a data map in a
    colour space, a map of a length in a scene whose unit is not that length's unit, a tangent;
  * a Normal Map node in the DirectX convention exports: the image is written again with its green
    channel flipped (`g' = 1 - g`) into `<stem>_opengl.<ext>`, and the written file is decoded here
    with a zlib-based PNG reader and a small EXR reader (the standard library only) and compared
    pixel by pixel - red, blue and alpha the same, green inverted - for an 8-bit PNG, a 32-bit float
    EXR and a half-float EXR; the same image in the OpenGL convention is copied byte for byte
    (SHA-256 equal) with no conversion recorded; a 16-bit PNG is converted exactly when Blender's
    writer keeps its values, else refused with a message that names the image and the format (the
    writer is measured first, so the check follows the build);
  * what Aether cannot represent but the export carries anyway is reported, not dropped: the
    capability probe for factor sub-sockets (none in this build), Blender material settings
    (blended or clipped alpha, backface culling, displacement, thickness), a linked Volume /
    Displacement / Thickness output;
  * the OBJ carries the UV layer Blender renders with (the active render one), which Blender's OBJ
    exporter alone does not write when another layer is the active one;
  * through the real operator: the library with a material's `description` and `tags` (the shared
    writer's file), the report JSON (statuses, maps, metadata, approximations, warnings, refusals,
    deterministic), reroutes between the node and the output, only the slots faces use are inspected,
    nothing is written when the option is off, an inexact graph on a used slot cancels the export
    before the scene and the library are written, and a converted normal map is in the library, in
    the report (`conversion` per texture) and on the console (one line per converted image).

With the environment variable `AETHER_FAIL_BEFORE=1` a failed check is recorded and the script goes on
(instead of stopping at the first failure) and exits 1 listing them: the fail-before run against the
exporter before this change shows every new item failing with that exporter's own message.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import struct
import sys
import tempfile
import tomllib
import zlib
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np
from mathutils import Euler, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_to_aether import openpbr_materials as adapter
from scene_to_aether import openpbr
from scene_to_aether.format import ConversionError

CHECKS = 0
REFUSED_GRAPHS = 0
# The fail-before mode: a failed check is recorded and the script goes on; it exits 1 listing them.
FAIL_BEFORE = os.environ.get("AETHER_FAIL_BEFORE") == "1"
FAILURES: list[str] = []
CURRENT = [""]


class section:
    """Names the checks made inside it; in the fail-before mode an exception inside is recorded instead of
    stopping the script, so every item gets its own line."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __enter__(self):
        CURRENT[0] = self.name
        return self

    def __exit__(self, kind, value, _traceback):
        if kind is not None and FAIL_BEFORE and kind is not SystemExit:
            FAILURES.append(f"[{self.name}] {kind.__name__}: {value}")
            print(f"FAIL [{self.name}]: {kind.__name__}: {value}")
            return True
        return False


def check(condition: object, message: str) -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        if FAIL_BEFORE:
            FAILURES.append(f"[{CURRENT[0]}] {message}")
            print(f"FAIL [{CURRENT[0]}]: {message}")
            return
        raise AssertionError(f"[{CURRENT[0]}] {message}")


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

# ---- capability probe: factor sub-sockets --------------------------------------------------

build = f"{bpy.app.version_string} ({bpy.app.build_hash.decode()})"
classes = adapter.factor_socket_classes()
check(all(isinstance(name, str) for name in classes) and adapter.factor_socket_classes() == classes, f"the probe of bpy.types is not stable: {classes}")
exposing = {socket.identifier: adapter.socket_texture_properties(socket) for socket in node.inputs}
exposing = {name: names for name, names in exposing.items() if names}
print(f"factor sub-sockets: {classes or 'no factor socket class'} defined, {len(exposing)} of the node's sockets expose a texture property ({build})")
if exposing:
    # A build with factor sub-sockets: the export has to name every socket that carries one.
    probe_material = bpy.data.materials.new("SubSockets")
    probe_material.node_tree.nodes.clear()
    probe_output = probe_material.node_tree.nodes.new("ShaderNodeOutputMaterial")
    probe_output.is_active_output = True
    probe_node = probe_material.node_tree.nodes.new(adapter.SURFACE_NODE)
    probe_material.node_tree.links.new(probe_node.outputs["BSDF"], probe_output.inputs["Surface"])
    result = adapter.export_material(probe_material, bpy.context.scene)
    for name, names in exposing.items():
        check(any(f"{name!r}" in warning and all(n in warning for n in names) for warning in result.warnings),
              f"the socket {name!r} exposes {names}, and the export does not say so: {result.warnings}")
else:
    check("NodeSocketColorFactor" not in classes, "NodeSocketColorFactor exists but exposes nothing: the probe misses it")


class _Properties:
    """The `bl_rna.properties` of a socket class, reduced to the names it exposes."""

    def __init__(self, names: tuple[str, ...]) -> None:
        self.names = names

    def __contains__(self, name: str) -> bool:
        return name in self.names


class _Socket:
    def __init__(self, names: tuple[str, ...]) -> None:
        self.identifier = "Base Color"
        self.bl_rna = SimpleNamespace(properties=_Properties(names))


# The probe reads the socket's RNA: a socket class that carries a texture property is seen by name.
for names, expected in ((("default_value", "texture"), ("texture",)), (("texture", "uv_map", "name"), ("texture", "uv_map")), (("default_value",), ())):
    found = adapter.socket_texture_properties(_Socket(names))
    check(found == expected, f"a socket exposing {names} reads as {found}, expected {expected}")
# And a socket that exposes one is named in the warnings, through the exporter's own path.
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

# ---- helpers ---------------------------------------------------------------------------------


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


def build_material(name: str, params: dict, base_dir: Path, scale_length: float = 1.0, flip_v: bool = False):
    material, output = new_material(name)
    surface = adapter.build_node(material.node_tree, params, base_dir, scale_length=scale_length, flip_v=flip_v)
    material.node_tree.links.new(surface.outputs["BSDF"], output.inputs["Surface"])
    return material


def surface_socket(material_name: str, identifier: str):
    node = next(node for node in bpy.data.materials[material_name].node_tree.nodes if node.bl_idname == adapter.SURFACE_NODE)
    return node.inputs[identifier].default_value


"""E2: the sampling-metadata case table of the OpenPBR material test (module level; read by the node-level checks
and by the operator-level table alike)."""


def image_material(name: str, image_path: Path):
    """A material whose surface is the OpenPBR node and whose Base Color takes an image in Non-Color:
    (material, surface node, image node)."""
    material, output = new_material(name)
    surface = material.node_tree.nodes.new(adapter.SURFACE_NODE)
    material.node_tree.links.new(surface.outputs["BSDF"], output.inputs["Surface"])
    image = material.node_tree.nodes.new("ShaderNodeTexImage")
    image.image = bpy.data.images.load(str(image_path), check_existing=True)
    image.image.colorspace_settings.name = "Non-Color"
    material.node_tree.links.new(image.outputs["Color"], surface.inputs["Base Color"])
    return material, surface, image


def coordinates(material, output="UV"):
    """A Texture Coordinate node and its `output` socket."""
    node = material.node_tree.nodes.new("ShaderNodeTexCoord")
    return node, node.outputs[output]


def chain_mapping(material, image, location=(0.0, 0.0, 0.0), rotation=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0), output="UV", mute=False):
    """A Mapping node (type Point) with constant inputs between whatever feeds the image node's Vector - the UV output
    of a Texture Coordinate node when nothing does - and the image node. Called twice, the second node follows the first."""
    node = material.node_tree.nodes.new("ShaderNodeMapping")
    node.vector_type = "POINT"
    node.inputs["Location"].default_value = location
    node.inputs["Rotation"].default_value = rotation
    node.inputs["Scale"].default_value = scale
    node.mute = mute
    fed = image.inputs["Vector"].links
    if fed:
        material.node_tree.links.new(fed[0].from_socket, node.inputs["Vector"])
    else:
        material.node_tree.links.new(coordinates(material, output)[1], node.inputs["Vector"])
    material.node_tree.links.new(node.outputs["Vector"], image.inputs["Vector"])
    return node


def link_value(material, mapping, name):
    """Drive a Mapping node's `name` input from a Value node."""
    value = material.node_tree.nodes.new("ShaderNodeValue")
    value.outputs[0].default_value = 2.0
    material.node_tree.links.new(value.outputs[0], mapping.inputs[name])
    return mapping


def reroute(material, mapping):
    """Put two reroute nodes between a Mapping node and the image node it feeds."""
    image = mapping.outputs["Vector"].links[0].to_node
    material.node_tree.links.remove(mapping.outputs["Vector"].links[0])
    first = material.node_tree.nodes.new("NodeReroute")
    second = material.node_tree.nodes.new("NodeReroute")
    material.node_tree.links.new(mapping.outputs["Vector"], first.inputs[0])
    material.node_tree.links.new(first.outputs[0], second.inputs[0])
    material.node_tree.links.new(second.outputs[0], image.inputs["Vector"])
    return mapping


def set_own(image, translation=None, rotation=None, scale=None):
    """The image node's own texture mapping."""
    if translation is not None:
        image.texture_mapping.translation = translation
    if rotation is not None:
        image.texture_mapping.rotation = rotation
    if scale is not None:
        image.texture_mapping.scale = scale


# What Blender holds in a float32 socket for these settings.
R30 = float(np.float32(math.radians(30.0)))
R45 = float(np.float32(math.radians(45.0)))
F01, F02, FM02, F03 = float(np.float32(0.1)), float(np.float32(0.2)), float(np.float32(-0.2)), float(np.float32(0.3))


def engine_keys(scale, rotation_rad, translation):
    """The `<map>_*` keys of a Blender-space transform, from the conversion written out again: with the OBJ's V flip the
    same texel is q' = (q.x, 1 - q.y), which conjugates the transform: scale (sx, sy), rotation -t, translation
    (tx - sy * sin t, 1 - ty - sy * cos t)."""
    cos, sin = math.cos(rotation_rad), math.sin(rotation_rad)
    sx, sy = scale
    keys = {}
    if (sx, sy) != (1.0, 1.0):
        keys["uv_scale"] = [sx, sy]
    if rotation_rad != 0.0:
        keys["uv_rotation"] = -math.degrees(rotation_rad)
    moved = (translation[0] - sy * sin, 1.0 - translation[1] - sy * cos)
    if moved != (0.0, 0.0):
        keys["uv_translation"] = [moved[0], moved[1]]
    return keys


def fold_keys(first, second):
    """The keys of two stages (a Mapping node, then the node's own mapping) folded, from the stage arithmetic written out
    here: the uniform-after-rotation and the non-uniform-after-no-rotation families."""
    (sx1, sy1), t1, (tx1, ty1) = first
    (sx2, sy2), t2, (tx2, ty2) = second
    if sx2 == sy2:
        return engine_keys((sx2 * sx1, sx2 * sy1), t1 + t2, (tx2 + math.cos(t2) * sx2 * tx1 - math.sin(t2) * sy2 * ty1, ty2 + math.sin(t2) * sx2 * tx1 + math.cos(t2) * sy2 * ty1))
    assert t1 == 0.0, "the two-stage fold is a triple only in the two families"
    return engine_keys((sx2 * sx1, sy2 * sy1), t2, (tx2 + math.cos(t2) * sx2 * tx1 - math.sin(t2) * sy2 * ty1, ty2 + math.sin(t2) * sx2 * tx1 + math.cos(t2) * sy2 * ty1))


OWN_UNIFORM = ((2.0, 2.0), R45, (F03, F01))  # the node's own mapping: a uniform scale folds after a rotation
OWN_NON_UNIFORM = ((2.0, 5.0), R30, (F03, F01))  # a non-uniform scale folds only after no rotation

# label -> (setup(material, image), the metadata keys the export must write, the approximations it must report,
# the fragments of its refusal - None for an exported case).
CASES: dict[str, tuple] = {}


def register(label: str, keys, approximations: int, fragments, setup) -> None:
    CASES[label] = (setup, keys, approximations, fragments)


register("texture_mapping only", {"uv_translation": [F01, -F02]}, 0, None,
         lambda m, i: set_own(i, translation=(F01, F02, 0.0)))
register("texture_mapping rotation", engine_keys((1.0, 1.0), R30, (0.0, 0.0)), 0, None,
         lambda m, i: set_own(i, rotation=(0.0, 0.0, R30)))
register("texture_mapping scale and rotation", engine_keys((2.0, 3.0), R30, (0.0, 0.0)), 0, None,
         lambda m, i: set_own(i, rotation=(0.0, 0.0, R30), scale=(2.0, 3.0, 1.0)))
register("texture_mapping z components", {}, 0, None,  # a flat lookup reads x and y alone
         lambda m, i: set_own(i, translation=(0.0, 0.0, 5.0), scale=(1.0, 1.0, 7.0)))
register("a Mapping node only", {"uv_translation": [F01, -F02]}, 0, None,
         lambda m, i: chain_mapping(m, i, location=(F01, F02, 0.0)))
register("a Mapping node rotating", engine_keys((2.0, 3.0), R30, (0.0, 0.0)), 0, None,
         lambda m, i: chain_mapping(m, i, rotation=(0.0, 0.0, R30), scale=(2.0, 3.0, 1.0)))
register("a Mapping node and the node's own mapping, foldable (uniform after a rotation)",
         fold_keys(((2.0, 3.0), R30, (F01, FM02)), OWN_UNIFORM), 0, None,
         lambda m, i: (chain_mapping(m, i, rotation=(0.0, 0.0, R30), scale=(2.0, 3.0, 1.0), location=(F01, FM02, 0.0)),
                       set_own(i, rotation=(0.0, 0.0, R45), scale=(2.0, 2.0, 1.0), translation=(F03, F01, 0.0))))
register("a Mapping node and the node's own mapping, foldable (non-uniform after no rotation)",
         fold_keys(((2.0, 3.0), 0.0, (F01, FM02)), OWN_NON_UNIFORM), 0, None,
         lambda m, i: (chain_mapping(m, i, scale=(2.0, 3.0, 1.0), location=(F01, FM02, 0.0)),
                       set_own(i, rotation=(0.0, 0.0, R30), scale=(2.0, 5.0, 1.0), translation=(F03, F01, 0.0))))
register("two Mapping nodes", engine_keys((6.0, 2.0), 0.0, (3.0 * F01, F02)), 0, None,
         lambda m, i: (chain_mapping(m, i, scale=(2.0, 2.0, 1.0), location=(F01, 0.0, 0.0)), chain_mapping(m, i, scale=(3.0, 1.0, 1.0), location=(0.0, F02, 0.0))))
register("a muted Mapping node is the identity", {}, 0, None,
         lambda m, i: chain_mapping(m, i, rotation=(0.0, 0.0, R30), mute=True))
register("a Mapping node through reroutes", {"uv_scale": [2.0, 1.0]}, 0, None,
         lambda m, i: reroute(m, chain_mapping(m, i, scale=(2.0, 1.0, 1.0))))
register("a Mapping node and the node's own mapping, not foldable", None, 0, ("30", "non-uniform scale", "scale-rotation-translation"),
         lambda m, i: (chain_mapping(m, i, rotation=(0.0, 0.0, R30), scale=(2.0, 3.0, 1.0)), set_own(i, scale=(2.0, 5.0, 1.0))))
register("a second Mapping node scaling non-uniformly after a rotation", None, 0, ("30", "non-uniform scale"),
         lambda m, i: (chain_mapping(m, i, rotation=(0.0, 0.0, R30)), chain_mapping(m, i, scale=(2.0, 5.0, 1.0))))


def _no_vector_second_mapping(material, image):
    first = chain_mapping(material, image, rotation=(0.0, 0.0, R30))
    chain_mapping(material, image)
    material.node_tree.links.remove(first.inputs["Vector"].links[0])


register("a Mapping node fed by a Mapping node with no vector", None, 0, ("nothing feeds the Vector input", "'Mapping'", "(0, 0, 0)"),
         _no_vector_second_mapping)
for kind in ("TEXTURE", "VECTOR", "NORMAL"):
    register(f"a Mapping node of type {kind.capitalize()}", None, 0, ("'Mapping'", f"type '{kind}'", "type Point"),
             lambda m, i, kind=kind: setattr(chain_mapping(m, i, scale=(2.0, 1.0, 1.0)), "vector_type", kind))
for axis, rotation in (("X", (R30, 0.0, 0.0)), ("Y", (0.0, R30, 0.0))):
    register(f"a Mapping node rotating about {axis}", None, 0, ("'Mapping'", "view axis"),
             lambda m, i, rotation=rotation: chain_mapping(m, i, rotation=rotation))
for name in ("Rotation", "Scale", "Location"):
    register(f"a Mapping node with a linked {name}", None, 0, ("'Mapping'", name, "node graph", "not constant"),
             lambda m, i, name=name: link_value(m, chain_mapping(m, i), name))
for label, setting, value, fragment in (
    ("a texture mapping of type Texture", "vector_type", "TEXTURE", "texture_mapping.vector_type = 'TEXTURE'"),
    ("a texture mapping projected as a cube", "mapping", "CUBE", "texture_mapping.mapping = 'CUBE'"),
    ("a texture mapping remapping its axes", "mapping_x", "Y", "texture_mapping.mapping = ('Y', 'Y', 'Z')"),
):
    register(label, None, 0, ("Image Texture", fragment),
             lambda m, i, setting=setting, value=value: setattr(i.texture_mapping, setting, value))
register("a texture mapping with a clamp", None, 0, ("Image Texture", "texture_mapping.use_min/use_max = (True, False)"),
         lambda m, i: setattr(i.texture_mapping, "use_min", True))
register("a texture mapping rotating about X", None, 0, ("Image Texture", "view axis"),
         lambda m, i: set_own(i, rotation=(R30, 0.0, 0.0)))
register("a texture mapping with a non-finite translation", None, 0, ("Image Texture", "non-finite"),
         lambda m, i: set_own(i, translation=(float("nan"), 0.0, 0.0)))

for extension, token in (("REPEAT", None), ("EXTEND", "clamp"), ("CLIP", "border"), ("MIRROR", "mirror")):
    register(f"extension {extension}", {} if token is None else {"wrap_u": token, "wrap_v": token}, 0, None,
             lambda m, i, extension=extension: setattr(i, "extension", extension))
for interpolation, keys, approximated in (("Linear", {}, 0), ("Closest", {"filter": "nearest"}, 0), ("Cubic", {"filter": "linear"}, 1), ("Smart", {"filter": "linear"}, 1)):
    register(f"interpolation {interpolation}", keys, approximated, None,
             lambda m, i, interpolation=interpolation: setattr(i, "interpolation", interpolation))

for projection, token in (("BOX", "box"), ("SPHERE", "sphere"), ("TUBE", "tube")):
    # Exact since T5b: Aether's projections are Blender's; no approximation is reported.
    register(f"projection {projection}", {"projection": token}, 0, None,
             lambda m, i, projection=projection: (setattr(i, "projection", projection), chain_mapping(m, i, output="Object")))
    register(f"projection {projection} fed by UV", None, 0, ("'UV'", "Object output", f"{projection.lower()} projection"),
             lambda m, i, projection=projection: (setattr(i, "projection", projection), chain_mapping(m, i, output="UV")))
    register(f"projection {projection} with a Mapping node", None, 0, ("Image Texture", "before it projects", "Flat projection"),
             lambda m, i, projection=projection: (setattr(i, "projection", projection), chain_mapping(m, i, scale=(2.0, 1.0, 1.0), output="Object")))
    register(f"projection {projection} with the node's own transform", None, 0, ("Image Texture", "texture mapping", "Flat projection"),
             lambda m, i, projection=projection: (setattr(i, "projection", projection), chain_mapping(m, i, output="Object"), set_own(i, translation=(F01, 0.0, 0.0))))
    register(f"projection {projection} with a blend", None, 0, ("Image Texture", "projection_blend = 0.25", "default blend of 0", "no Aether key"),
             lambda m, i, projection=projection: (setattr(i, "projection", projection), chain_mapping(m, i, output="Object"), setattr(i, "projection_blend", 0.25)))
register("a projection without a vector", None, 0, ("Image Texture", "projection = 'BOX'", "nothing feeds", "Object output"),
         lambda m, i: setattr(i, "projection", "BOX"))
for output in ("Generated", "Normal", "Camera", "Window", "Reflection"):
    register(f"the {output} output", None, 0, (f"'{output}'", "another coordinate system", "no projection for"),
             lambda m, i, output=output: m.node_tree.links.new(coordinates(m, output)[1], i.inputs["Vector"]))
register("the Object output on a flat projection", None, 0, ("Image Texture", "'Object'", "flat projection reads its UV output"),
         lambda m, i: m.node_tree.links.new(coordinates(m, "Object")[1], i.inputs["Vector"]))
register("a Texture Coordinate node bound to another object", None, 0, ("Texture Coordinate", "'Ref'", "object space of the instance itself"),
         lambda m, i: (setattr(i, "projection", "BOX"), setattr(coordinates(m, "Object")[0], "object", bpy.data.objects.new("Ref", None)),
                       m.node_tree.links.new(next(n for n in m.node_tree.nodes if n.bl_idname == "ShaderNodeTexCoord").outputs["Object"], i.inputs["Vector"])))
register("a Texture Coordinate node reading the instancer's parent", None, 0, ("Texture Coordinate", "from_instancer"),
         lambda m, i: (setattr(i, "projection", "BOX"), setattr(coordinates(m, "Object")[0], "from_instancer", True),
                       m.node_tree.links.new(next(n for n in m.node_tree.nodes if n.bl_idname == "ShaderNodeTexCoord").outputs["Object"], i.inputs["Vector"])))


def _uv_map_instancer(material, image):
    uv = material.node_tree.nodes.new("ShaderNodeUVMap")
    uv.from_instancer = True
    material.node_tree.links.new(uv.outputs["UV"], image.inputs["Vector"])


def _combine_xyz(material, image):
    material.node_tree.links.new(material.node_tree.nodes.new("ShaderNodeCombineXYZ").outputs["Vector"], image.inputs["Vector"])


register("a UV Map node reading the instancer's parent", None, 0, ("UV Map", "from_instancer"), _uv_map_instancer)
register("a Combine XYZ node", None, 0, ("ShaderNodeCombineXYZ", "no projection for a vector a node computes"), _combine_xyz)

def metadata_of(table, map_key="map_base_color"):
    """The sampling metadata of `map_key` in a table: key without the map -> value."""
    return {key[len(map_key) + 1:]: value for key, value in table.items() if key.startswith(f"{map_key}_") and key != f"{map_key}_colorspace"}


def close(got, want, tolerance=1.0e-9):
    if isinstance(want, str):
        return got == want
    if isinstance(want, (list, tuple)):
        return isinstance(got, list) and len(got) == len(want) and all(math.isclose(float(a), float(b), rel_tol=tolerance, abs_tol=tolerance) for a, b in zip(got, want))
    return math.isclose(float(got), float(want), rel_tol=tolerance, abs_tol=tolerance)


def same_metadata(got, want, label):
    check(set(got) == set(want), f"{label}: keys {sorted(got)}, expected {sorted(want)}")
    for key, value in want.items():
        check(close(got.get(key), value), f"{label}: {key} = {got.get(key)!r}, expected {value!r}")


EXPORTED_CASES = [label for label, (setup, keys, approximations, fragments) in CASES.items() if fragments is None]
REFUSED_CASES = [label for label, (setup, keys, approximations, fragments) in CASES.items() if fragments is not None]



def broken_material(name: str, base_dir: Path):
    """A material whose graph is refused by the export: its Image Texture node colour-corrects the image."""
    material = build_material(name, {"map_base_color": "albedo.png"}, base_dir)
    next(node for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeTexImage").color_mapping.brightness = 1.5
    return material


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


# ---- image codecs (standard library only): known files in, the exporter's files out ------------------
# The exporter's normal-map conversion is judged by decoding what it wrote, independently of Blender:
# a PNG writer for the sources, a PNG reader for the 8- and 16-bit files Blender writes, and a small
# uncompressed EXR writer and reader (float and half channels, no or RLE compression - Blender's
# codec "None" is RLE in the file).


def png_chunk(tag: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)


def write_png(path: Path, width: int, height: int, pixels, bit_depth: int, color_type: int = 6) -> None:
    """A PNG without interlace, filter None: `pixels` are (R, G, B, A) ints below `2 ** bit_depth`,
    row by row from the top; `color_type` 6 writes them as RGBA, 2 as RGB (the alpha dropped)."""

    step = bit_depth // 8
    channels = {6: (0, 1, 2, 3), 2: (0, 1, 2)}[color_type]
    raw = b"".join(
        b"\x00" + b"".join(pixel[c].to_bytes(step, "big") for pixel in pixels[y * width : (y + 1) * width] for c in channels)
        for y in range(height)
    )
    header = struct.pack(">IIBBBBB", width, height, bit_depth, color_type, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header) + png_chunk(b"IDAT", zlib.compress(raw)) + png_chunk(b"IEND", b""))


def read_png(path: Path):
    """Decode a PNG this script did not write: (`pixels` as (R, G, B, A) ints from the top row,
    bit depth, colour type). Grey, RGB, grey + alpha, palette and RGBA files at 8 or 16 bits without
    interlace, with the five row filters - what Blender writes."""

    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path}: not a PNG"
    idat = b""
    palette = None
    pos = 8
    while pos < len(data):
        length, tag = struct.unpack(">I4s", data[pos : pos + 8])
        body = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit_depth, color_type, _compression, _filter, interlace = struct.unpack(">IIBBBBB", body)
        elif tag == b"IDAT":
            idat += body
        elif tag == b"PLTE":
            palette = body
        elif tag == b"IEND":
            break
    assert interlace == 0, f"{path}: interlaced"
    assert bit_depth in (8, 16), f"{path}: {bit_depth} bits"
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    step = bit_depth // 8
    stride = width * channels * step
    raw = zlib.decompress(idat)
    previous = bytearray(stride)
    rows = []
    pos = 0
    for _ in range(height):
        row_filter = raw[pos]
        row = bytearray(raw[pos + 1 : pos + 1 + stride])
        pos += 1 + stride
        for i in range(stride):
            left = row[i - channels * step] if i >= channels * step else 0
            up = previous[i]
            corner = previous[i - channels * step] if i >= channels * step else 0
            if row_filter == 1:
                row[i] = (row[i] + left) & 255
            elif row_filter == 2:
                row[i] = (row[i] + up) & 255
            elif row_filter == 3:
                row[i] = (row[i] + (left + up) // 2) & 255
            elif row_filter == 4:
                pa, pb, pc = abs(up - corner), abs(left - corner), abs(left + up - 2 * corner)
                row[i] = (row[i] + (left if pa <= pb and pa <= pc else up if pb <= pc else corner)) & 255
            else:
                assert row_filter == 0, f"{path}: filter {row_filter}"
        rows.append(bytes(row))
        previous = row
    pixels = []
    for row in rows:
        for x in range(width):
            def sample(channel, row=row, x=x):
                start = x * channels * step + channel * step
                return int.from_bytes(row[start : start + step], "big")

            if color_type == 0:
                pixels.append((sample(0),) * 3 + (255,))
            elif color_type == 2:
                pixels.append((sample(0), sample(1), sample(2), 255))
            elif color_type == 3:
                index = sample(0)
                pixels.append((*palette[index * 3 : index * 3 + 3], 255))
            elif color_type == 4:
                pixels.append((sample(0),) * 3 + (sample(1),))
            else:
                pixels.append((sample(0), sample(1), sample(2), sample(3)))
    return pixels, bit_depth, color_type


def _exr_attribute(name: str, kind: str, body: bytes) -> bytes:
    return name.encode() + b"\x00" + kind.encode() + b"\x00" + struct.pack("<i", len(body)) + body


def write_exr(path: Path, width: int, height: int, pixels, half: bool = False) -> None:
    """An uncompressed single-part scanline EXR with the channels A, B, G, R (float32, or float16 with
    `half`): `pixels` are (R, G, B, A) in scanline order, y = 0 - the top row - first. Within a scan
    line the data of each channel are contiguous, in alphabetical channel order (the OpenEXR layout)."""

    channels = b"".join(name.encode() + b"\x00" + struct.pack("<iB3xii", 1 if half else 2, 0, 1, 1) for name in "ABGR")
    window = struct.pack("<4i", 0, 0, width - 1, height - 1)
    header = b"".join([
        _exr_attribute("channels", "chlist", channels + b"\x00"),
        _exr_attribute("compression", "compression", b"\x00"),
        _exr_attribute("dataWindow", "box2i", window),
        _exr_attribute("displayWindow", "box2i", window),
        _exr_attribute("lineOrder", "lineOrder", b"\x00"),
        _exr_attribute("pixelAspectRatio", "float", struct.pack("<f", 1.0)),
        _exr_attribute("screenWindowCenter", "v2f", struct.pack("<2f", 0.0, 0.0)),
        _exr_attribute("screenWindowWidth", "float", struct.pack("<f", 1.0)),
        b"\x00",
    ])
    sample = "e" if half else "f"
    rows = []
    for y in range(height):
        line = pixels[y * width : (y + 1) * width]
        data = b"".join(struct.pack(f"<{width}{sample}", *(pixel[channel] for pixel in line)) for channel in (3, 2, 1, 0))
        rows.append(struct.pack("<ii", y, len(data)) + data)
    start = 8 + len(header) + 8 * height
    offsets = b"".join(struct.pack("<Q", start + sum(len(row) for row in rows[:i])) for i in range(height))
    path.write_bytes(b"\x76\x2f\x31\x01" + struct.pack("<i", 2) + header + offsets + b"".join(rows))


def _rle(block: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(block):
        count = block[i]
        i += 1
        if count > 128:
            out += block[i : i + 257 - count]
            i += 257 - count
        elif count < 128:
            out += bytes([block[i]]) * (count + 1)
            i += 1
    return bytes(out)


def read_exr(path: Path):
    """Decode a single-part scanline EXR with the channels A, B, G, R (float32 or float16 alike) and
    no or RLE compression: (`pixels` as (R, G, B, A) float32 from the top row, the channel pixel types
    (1 half, 2 float), the compression (0 none, 1 RLE))."""

    data = path.read_bytes()
    assert data[:4] == b"\x76\x2f\x31\x01", f"{path}: not an EXR"
    version = struct.unpack("<i", data[4:8])[0]
    assert version & 0xFF == 2 and version & 0x1E00 == 0, f"{path}: version {version}"
    pos = 8
    attributes = {}
    while True:
        end = data.index(b"\x00", pos)
        name = data[pos:end].decode()
        pos = end + 1
        if not name:
            break
        end = data.index(b"\x00", pos)
        kind = data[pos:end].decode()
        pos = end + 1
        size = struct.unpack("<i", data[pos : pos + 4])[0]
        pos += 4
        attributes[name] = (kind, data[pos : pos + size])
        pos += size
    compression = attributes["compression"][1][0]
    assert compression in (0, 1), f"{path}: compression {compression}"
    x_min, y_min, x_max, y_max = struct.unpack("<4i", attributes["dataWindow"][1])
    width, height = x_max - x_min + 1, y_max - y_min + 1
    chlist = attributes["channels"][1]
    types = {}
    q = 0
    while chlist[q] != 0:
        end = chlist.index(b"\x00", q)
        types[chlist[q:end].decode()] = struct.unpack_from("<i", chlist, end + 1)[0]
        q = end + 17
    assert list(types) == ["A", "B", "G", "R"], f"{path}: channels {list(types)}"
    assert len(set(types.values())) == 1, f"{path}: channel types {types}"
    sample = "e" if types["A"] == 1 else "f"
    offsets = struct.unpack_from(f"<{height}Q", data, pos)
    pixels = []
    for offset in offsets:
        _y, size = struct.unpack_from("<ii", data, offset)
        block = data[offset + 8 : offset + 8 + size]
        if compression == 1:
            block = _rle(block)
        stride = width * (2 if sample == "e" else 4)
        planes = [struct.unpack_from(f"<{width}{sample}", block, plane * stride) for plane in range(4)]
        for a, b, g, r in zip(*planes):
            pixels.append((r, g, b, a))
    assert len(pixels) == width * height, f"{path}: {len(pixels)} pixels in a {width} x {height} window"
    return pixels, types, compression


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

    # ---- the probe's warning path, on a real material ----------------------------------------
    real_probe = adapter.socket_texture_properties
    adapter.socket_texture_properties = lambda socket: ("texture", "uv_map") if socket.identifier == "Base Color" else ()
    try:
        probed = adapter.export_material(build_material("Probed", {"base_color": [0.5, 0.5, 0.5]}, images), scene)
    finally:
        adapter.socket_texture_properties = real_probe
    check(probed.status == adapter.EXPORTED and probed.textures == [] and probed.ignored_outputs == [],
          f"the probe must not change the export: {probed.status} {probed.textures} {probed.ignored_outputs}")
    check(any("'Base Color'" in warning and "texture, uv_map" in warning and "not read yet" in warning for warning in probed.warnings),
          f"a socket with texture properties is not named in the warnings: {probed.warnings}")
    check(not any("'Base Weight'" in warning for warning in probed.warnings), f"a socket without texture properties is reported: {probed.warnings}")
    check(probed.description == "" and probed.tags == [] and probed.node_type == adapter.SURFACE_NODE and probed.node != "",
          f"the export record of a material: {probed}")

    # ---- round trip: Aether -> Blender -> Aether is the same table --------------------------
    exported = adapter.material_parameters(build_material("Round", params, images), scene)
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
    # The export record lists every map with its image, its file, its path and its colour space.
    record = adapter.export_material(bpy.data.materials["Round"], scene)
    check([texture.map for texture in record.textures] == sorted(MAPS), f"the maps of the record: {[texture.map for texture in record.textures]}")
    for texture in record.textures:
        check(texture.image == MAPS[texture.map] and texture.source == (images / MAPS[texture.map]).as_posix()
              and texture.path == (images / MAPS[texture.map]).as_posix()
              and texture.colorspace == exported[f"{texture.map}_colorspace"],
              f"the record of {texture.map}: {texture}")
    check(record.warnings == [] and record.status == adapter.EXPORTED and record.node == next(
        n.name for n in bpy.data.materials["Round"].node_tree.nodes if n.bl_idname == adapter.SURFACE_NODE),
        f"a default material has nothing to warn about: {record.warnings}")
    print(f"round trip: {len(exported)} keys are the table they were built from")

    # ---- one physical length in a metre scene and in a centimetre scene ---------------------
    scene.unit_settings.scale_length = 1.0
    metre = adapter.material_parameters(build_material("Metre", {"transmission_depth": 2.0, "thin_film_thickness": 0.35, "subsurface_radius": 1.5}, images), scene)
    scene.unit_settings.scale_length = 0.01
    centimetre = adapter.material_parameters(build_material("Centimetre", {"transmission_depth": 2.0, "thin_film_thickness": 0.35, "subsurface_radius": 1.5}, images, scale_length=0.01), scene)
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
    def graph(name: str, colorspace: str = "Non-Color"):
        material, surface, image = image_material(name, images / "orm.png")
        image.image.colorspace_settings.name = colorspace
        return material, surface, image

    def separate(material, image):
        node = material.node_tree.nodes.new("ShaderNodeSeparateColor")
        material.node_tree.links.new(image.outputs["Color"], node.inputs["Color"])
        return node

    def refuses(material, *fragments: str, label: str) -> None:
        global REFUSED_GRAPHS
        REFUSED_GRAPHS += 1
        result = adapter.export_material(material, scene)
        check(result.status == adapter.REFUSED and result.params is None and result.textures == [],
              f"{label}: exported, although it is not exact")
        refused(result.refused[0], *fragments)
        try:
            adapter.material_parameters(material, scene)
            raise AssertionError(f"{label}: material_parameters did not raise")
        except ConversionError as error:
            check(str(error) == result.refused[0], f"{label}: material_parameters raises {error!r}, the record says {result.refused[0]!r}")

    material, surface, image = graph("Mapping")
    mapping = material.node_tree.nodes.new("ShaderNodeMapping")
    material.node_tree.links.new(mapping.outputs["Vector"], image.inputs["Vector"])
    material.node_tree.links.new(image.outputs["Color"], surface.inputs["Base Color"])
    with section("a Mapping node with nothing at its Vector input is refused, naming the node"):
        refuses(material, "Mapping", "nothing feeds the Vector input", label="a Mapping node")

    material, surface, image = graph("ColourIntoFloat")
    material.node_tree.links.new(image.outputs["Color"], surface.inputs["Specular Roughness"])
    refuses(material, "specular_roughness", "luminance", "red channel", label="a colour plugged into a float socket")

    material, surface, image = graph("GreenChannel")
    sep = separate(material, image)
    material.node_tree.links.new(sep.outputs["Green"], surface.inputs["Coat Weight"])
    refuses(material, "coat_weight", "Green", label="a channel other than red")

    material, surface, image = graph("MathNode")
    sep = separate(material, image)
    multiply = material.node_tree.nodes.new("ShaderNodeMath")
    multiply.operation = "MULTIPLY"
    multiply.inputs[1].default_value = 2.0
    material.node_tree.links.new(sep.outputs["Red"], multiply.inputs[0])
    material.node_tree.links.new(multiply.outputs[0], surface.inputs["Coat Weight"])
    refuses(material, "coat_weight", "ShaderNodeMath", "no OpenPBR equivalent", label="a math node on another input")

    material, surface, image = graph("NormalStrength")
    normal_map = material.node_tree.nodes.new("ShaderNodeNormalMap")
    normal_map.inputs["Strength"].default_value = 0.5
    material.node_tree.links.new(image.outputs["Color"], normal_map.inputs["Color"])
    material.node_tree.links.new(normal_map.outputs["Normal"], surface.inputs[adapter.socket_name("geometry_normal")])
    refuses(material, "geometry_normal", "Normal Map node", "strength", label="a normal-map strength other than 1")

    material, surface, image = graph("NotTexturable")
    sep = separate(material, image)
    material.node_tree.links.new(sep.outputs["Red"], surface.inputs[adapter.socket_name("geometry_thin_walled")])
    check(surface.inputs[adapter.socket_name("geometry_thin_walled")].is_linked, "the Boolean socket did not take the link")
    refuses(material, "geometry_thin_walled", "binds no texture", label="a map of the input Aether cannot texture")

    material, surface, image = graph("ImageIntoTangent")
    material.node_tree.links.new(image.outputs["Color"], surface.inputs[adapter.socket_name("geometry_tangent")])
    refuses(material, "geometry_tangent", "per shading point", "map_geometry_tangent", "texture coordinates", "no conversion",
            label="an image plugged into a tangent socket")
    material, surface, image = graph("NodeIntoCoatTangent")
    tangent = material.node_tree.nodes.new("ShaderNodeTangent")
    material.node_tree.links.new(tangent.outputs["Tangent"], surface.inputs[adapter.socket_name("geometry_coat_tangent")])
    refuses(material, "geometry_coat_tangent", "ShaderNodeTangent", "per shading point", "map_geometry_coat_tangent",
            label="a Tangent node plugged into the coat tangent socket")

    material, surface, image = graph("OtherCoordinates")
    uv = material.node_tree.nodes.new("ShaderNodeUVMap")
    uv.uv_map = "second"
    material.node_tree.links.new(uv.outputs["UV"], image.inputs["Vector"])
    material.node_tree.links.new(image.outputs["Color"], surface.inputs["Base Color"])
    with section("a UV Map node naming a layer the export does not carry is refused, naming the layer"):
        refuses(material, "UV Map node", f"'{uv.name}'", "'second'", "active render UV layer", label="a second UV layer")

    material, surface, image = graph("ConstantNode")
    rgb = material.node_tree.nodes.new("ShaderNodeRGB")
    material.node_tree.links.new(rgb.outputs["Color"], surface.inputs["Base Color"])
    refuses(material, "base_color", "ShaderNodeRGB", "no OpenPBR equivalent", label="a constant node")

    # ---- the V flip: Blender's transform and Aether's on the flipped coordinate land on the same texel -----------
    # Aether looks a map up as p' = translation + Rot(rotation) * (scale * p), Rot(t) = [[cos t, -sin t], [sin t, cos t]]
    # (Aether README, Texture metadata), on the texture coordinates of the OBJ, whose V the exporter flips. The oracle for
    # Blender's side is mathutils - Blender's own Euler and matrix code: the Mapping node applies the scale, then the
    # rotation about the view axis, then the translation (Cycles svm_mapping, EEVEE mapping_point).
    def aether_lookup(scale, rotation_deg, translation, u, v):
        """The Aether formula, written out from the README, on an Aether coordinate (u, v)."""
        theta = math.radians(rotation_deg)
        cos, sin = math.cos(theta), math.sin(theta)
        su, sv = scale[0] * u, scale[1] * v
        return translation[0] + cos * su - sin * sv, translation[1] + sin * su + cos * sv

    def blender_lookup(scale, rotation_rad, translation, u, v):
        """Blender's side through mathutils: scale, Euler XYZ rotation (the Z component alone), translation."""
        rotated = Euler((0.0, 0.0, rotation_rad), "XYZ").to_matrix() @ Vector((scale[0] * u, scale[1] * v, 0.0))
        return translation[0] + rotated.x, translation[1] + rotated.y

    def plain_lookup(scale, rotation_rad, translation, u, v):
        """The same in plain doubles (mathutils is float32): the control that keeps the tolerance honest."""
        cos, sin = math.cos(rotation_rad), math.sin(rotation_rad)
        su, sv = scale[0] * u, scale[1] * v
        return translation[0] + cos * su - sin * sv, translation[1] + sin * su + cos * sv

    GRID = [(u, v) for u in (0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0, 1.375, -0.2) for v in (0.0, 0.05, 0.2, 0.5, 0.8, 0.95, 1.0, 1.25, -0.5)]
    W, H = 64, 48  # the texel grid the two lookups have to agree on
    TRIPLES = [  # scale, rotation in degrees, translation - a transform as Blender holds it
        ((1.0, 1.0), 0.0, (0.0, 0.0)), ((1.0, 1.0), 0.0, (0.1, 0.2)), ((2.0, 0.5), 0.0, (0.0, 0.0)),
        ((1.0, 1.0), 90.0, (0.0, 0.0)), ((1.0, 1.0), -37.5, (0.0, 0.0)), ((1.0, 1.0), 30.0, (0.3, -0.2)),
        ((2.0, 3.0), 45.0, (0.1, 0.25)), ((-1.5, 2.0), 200.0, (-0.3, 0.4)), ((2.0, 3.0), 0.0, (0.0, 0.0)), ((0.0, 1.0), 0.0, (0.0, 0.0)),
    ]
    with section("the V flip: Blender's transform and Aether's on the flipped coordinate land on the same texel"):
        worst, texels = 0.0, 0
        for scale, degrees, translation in TRIPLES:
            aether = adapter.engine_space_transform(adapter.UvTransform(scale, math.radians(degrees), translation))
            for u, v in GRID:
                q_b = blender_lookup(scale, math.radians(degrees), translation, u, v)  # Blender: v up, the first image row at v = 1
                q_a = aether_lookup(aether.scale, math.degrees(aether.rotation), aether.translation, u, 1.0 - v)  # the OBJ's flipped v
                worst = max(worst, abs(q_a[0] - q_b[0]), abs(q_a[1] - (1.0 - q_b[1])))
                # The same texel: Blender reads the row (1 - v) * H from the top, Aether the row v * H.
                texel_b = (math.floor(q_b[0] * W) % W, math.floor((1.0 - q_b[1]) * H) % H)
                texel_a = (math.floor(q_a[0] * W) % W, math.floor(q_a[1] * H) % H)
                edge = min(abs(q_b[0] * W - round(q_b[0] * W)), abs(q_b[1] * H - round(q_b[1] * H)))  # the oracle is float32: within 1e-3 of an edge the texel is ambiguous
                if edge > 1.0e-3:
                    texels += 1
                    check(texel_a == texel_b, f"{scale} {degrees} {translation} at {(u, v)}: Blender's texel {texel_b}, Aether's {texel_a}")
        check(worst <= 1.0e-6, f"the converted transform and Blender's differ by {worst:.3e} on the flipped coordinate (tolerance 1e-6)")
        # mathutils' convention is the oracle: a plain double formula agrees with it to float32, and the negative
        # control - the rotation left unconverted - is seen to differ.
        check(max(abs(a - b) for p in GRID for a, b in zip(blender_lookup((2.0, 3.0), math.radians(45.0), (0.1, 0.25), *p), plain_lookup((2.0, 3.0), math.radians(45.0), (0.1, 0.25), *p))) < 1.0e-5,
              "mathutils' Euler XYZ rotation about Z and the written formula disagree")
        q_b = blender_lookup((1.0, 1.0), math.radians(90.0), (0.0, 0.0), 0.25, 0.0)
        converted = adapter.engine_space_transform(adapter.UvTransform((1.0, 1.0), math.radians(90.0), (0.0, 0.0)))
        q_converted = aether_lookup(converted.scale, math.degrees(converted.rotation), converted.translation, 0.25, 1.0)
        q_unconverted = aether_lookup((1.0, 1.0), 90.0, (0.0, 0.0), 0.25, 1.0)
        check(abs(q_unconverted[1] - (1.0 - q_b[1])) > 0.1 and abs(q_converted[1] - (1.0 - q_b[1])) <= 1.0e-6 and abs(q_converted[0] - q_b[0]) <= 1.0e-6,
              f"the negative control does not discriminate: unconverted {q_unconverted}, converted {q_converted}, Blender {q_b}")
        # The conversion is its own inverse, and without the OBJ flip the engine's coordinates are Blender's.
        for scale, degrees, translation in TRIPLES:
            blender = adapter.UvTransform(scale, math.radians(degrees), translation)
            back = adapter.engine_space_transform(adapter.engine_space_transform(blender))
            check(all(math.isclose(a, b, rel_tol=0.0, abs_tol=1.0e-12) for a, b in zip((*back.scale, back.rotation, *back.translation), (*blender.scale, blender.rotation, *blender.translation))),
                  f"converting {blender} twice gives {back}")
            check(adapter.engine_space_transform(blender, flip_v=False) == blender, "without the V flip the transform must be unchanged")
        print(f"V flip: {len(TRIPLES)} transforms on {len(GRID)} points land on the same texel in Blender's and Aether's coordinates ({texels} unambiguous); mathutils is the oracle")

    with section("the fold of a Mapping node and the node's own texture mapping"):
        identity = adapter.UvTransform((1.0, 1.0), 0.0, (0.0, 0.0))
        check(identity.is_identity() and not adapter.UvTransform((2.0, 1.0), 0.0, (0.0, 0.0)).is_identity(), "the identity transform is not recognised")
        first = adapter.UvTransform((2.0, 3.0), math.radians(30.0), (0.1, -0.2))  # a Mapping node
        unrotated = adapter.UvTransform((2.0, 3.0), 0.0, (0.1, -0.2))
        for first_stage, second in (  # the node's own texture mapping: the two families that fold
            (first, adapter.UvTransform((2.0, 2.0), math.radians(45.0), (0.3, 0.1))),  # a uniform scale after a rotation
            (unrotated, adapter.UvTransform((2.0, 5.0), 0.0, (0.3, 0.1))),  # a non-uniform scale after no rotation
            (unrotated, adapter.UvTransform((2.0, 2.0), 0.0, (0.3, 0.1))),
        ):
            folded = adapter.compose_transforms(first_stage, second, "the fold")
            for u, v in GRID:
                staged = blender_lookup(second.scale, second.rotation, second.translation, *blender_lookup(first_stage.scale, first_stage.rotation, first_stage.translation, u, v))
                direct = plain_lookup(folded.scale, folded.rotation, folded.translation, u, v)
                check(abs(staged[0] - direct[0]) <= 2.0e-6 and abs(staged[1] - direct[1]) <= 2.0e-6, f"the fold of {first_stage} and {second}: the two stages give {staged}, the folded transform {direct} at {(u, v)}")
        try:
            adapter.compose_transforms(adapter.UvTransform((1.0, 1.0), math.radians(30.0), (0.0, 0.0)), adapter.UvTransform((2.0, 3.0), 0.0, (0.0, 0.0)), "the Mapping node 'M'")
            raise AssertionError("a rotation followed by a non-uniform scale was folded")
        except ConversionError as error:
            refused(str(error), "the Mapping node 'M'", "30", "non-uniform scale", "not a scale-rotation-translation triple")
        check(adapter.compose_transforms(identity, first, "x") == first and adapter.compose_transforms(first, identity, "x") == first, "the identity does not fold neutrally")
        print("fold: a Mapping node and the node's own texture mapping compose as the two stages do; a rotation before a non-uniform scale is refused")

    # ---- how an Image Texture node samples its image: every case of the table, read from the node -------------------
    def sampled(material, **options):
        """The table of `material` through the adapter (raises the refusal) and its export record."""
        record = adapter.export_material(material, scene, **options)
        if record.status == adapter.EXPORTED:
            return record.params, record
        raise ConversionError(record.refused[0])


    PROJECTION_TOKENS = {"BOX": "box", "SPHERE": "sphere", "TUBE": "tube"}
    for label in EXPORTED_CASES:
        with section(f"exported through a node: {label}"):
            setup, keys, approximations, _fragments = CASES[label]
            material, _surface, image = image_material(f"Exported: {label}", images / "orm.png")
            setup(material, image)
            table, record = sampled(material)
            same_metadata(metadata_of(table), keys, label)
            openpbr.validate_parameters(table, label)
            texture = next(t for t in record.textures if t.map == "map_base_color")
            check(texture.metadata == metadata_of(table) and len(texture.approximations) == approximations and len(record.approximations) == approximations,
                  f"{label}: the record of the map: {texture.metadata} {texture.approximations}, the material's {record.approximations}")
            check(texture.approximations == [text.split("approximation: ", 1)[1] for text in record.approximations] if approximations else texture.approximations == [],
                  f"{label}: the map's approximations are not the console lines': {texture.approximations} {record.approximations}")
            for text in record.approximations:
                refused(text, f"material 'Exported: {label}'", "map_base_color", "approximation: the Image Texture node", "'Image Texture'", "'orm.png'")
            if label.startswith("projection ") and label.count(" ") == 2:
                # Exact since T5b: a projection is exported with no approximation, on the map or the material.
                projection = label.split()[1]
                check(texture.approximations == [] and record.approximations == [], f"{label}: a projection is reported as an approximation: {record.approximations}")
                check(PROJECTION_TOKENS[projection] == keys["projection"], f"{label}: exported {keys}, expected projection {PROJECTION_TOKENS[projection]!r}")
            if label.startswith("interpolation ") and approximations:
                refused(record.approximations[0], f"interpolates with '{label.split()[1]}'", "filter = 'linear'", "no cubic filter")
    for label in REFUSED_CASES:
        with section(f"refused through a node: {label}"):
            setup, _keys, _approximations, fragments = CASES[label]
            material, _surface, image = image_material(f"Refused: {label}", images / "orm.png")
            setup(material, image)
            refuses(material, *fragments, label=label)
    print(f"sampling through a node: {len(EXPORTED_CASES)} settings exported with their keys ({sum(1 for label in EXPORTED_CASES if CASES[label][2])} reported as approximations), {len(REFUSED_CASES)} refused, each naming its node")

    with section("a UV Map node and the layer the export carries"):
        for uv_layers, accepted in ((None, False), ({"UVMap"}, True), (set(), True), ({"second"}, False), ({"UVMap", "second"}, False)):
            material, _surface, image = image_material(f"UV Map {sorted(uv_layers) if uv_layers is not None else None}", images / "orm.png")
            uv = material.node_tree.nodes.new("ShaderNodeUVMap")
            uv.uv_map = "UVMap"
            material.node_tree.links.new(uv.outputs["UV"], image.inputs["Vector"])
            result = adapter.export_material(material, scene, uv_layers=uv_layers)
            check((result.status == adapter.EXPORTED) == accepted, f"a UV Map node naming 'UVMap' with the meshes' layers {uv_layers}: {result.status} {result.refused}")
            if not accepted:
                refused(result.refused[0], "UV Map node", f"'{uv.name}'", "'UVMap'", "active render UV layer", "not known to this export" if uv_layers is None else "'second'")
            else:
                check(metadata_of(result.params) == {}, f"an accepted UV Map node wrote keys: {metadata_of(result.params)}")
        # A UV Map node and a Mapping node before the image: the named layer is the coordinate system, the Mapping node the transform.
        material, _surface, image = image_material("UV Map then Mapping", images / "orm.png")
        uv = material.node_tree.nodes.new("ShaderNodeUVMap")
        material.node_tree.links.new(uv.outputs["UV"], chain_mapping(material, image, scale=(2.0, 1.0, 1.0)).inputs["Vector"])
        same_metadata(metadata_of(sampled(material, uv_layers={"UVMap"})[0]), {"uv_scale": [2.0, 1.0]}, "a Mapping node after a UV Map node")
        print("UV Map node: naming the active render layer of every mesh is the uv projection; an unknown mesh, a layer the export does not carry or meshes that disagree are refused, naming the layer")

    with section("defaults write no metadata key; the V flip option; the packed map"):
        material, _surface, image = image_material("Defaults", images / "orm.png")
        check(adapter._unexported_texture_settings(image) == [] and adapter._texture_sampling(image, None, True) == ({}, []),
              f"a new Image Texture node: {adapter._unexported_texture_settings(image)} {adapter._texture_sampling(image, None, True)}")
        mapping = chain_mapping(material, image)  # a Mapping node at its defaults is the identity
        check(metadata_of(sampled(material)[0]) == {}, "a Mapping node at its defaults wrote keys")
        mapping.inputs["Rotation"].default_value = (0.0, 0.0, R30)
        same_metadata(metadata_of(sampled(material)[0]), engine_keys((1.0, 1.0), R30, (0.0, 0.0)), "a rotated Mapping node")
        same_metadata(metadata_of(adapter.material_parameters(material, scene, flip_uv_v=False)), {"uv_rotation": math.degrees(R30)}, "the same without the V flip: Blender's transform unchanged")
        mapping.inputs["Rotation"].default_value = (0.0, 0.0, 0.0)
        mapping.inputs["Location"].default_value = (F01, F02, 0.0)
        same_metadata(metadata_of(adapter.material_parameters(material, scene, flip_uv_v=False)), {"uv_translation": [F01, F02]}, "a translation without the V flip")
        same_metadata(metadata_of(sampled(material)[0]), {"uv_translation": [F01, -F02]}, "a translation with the V flip")
        # The packed map_orm: two nodes reading one image have to sample it alike.
        material, surface, image = graph("PackedDiffering")
        material.node_tree.links.new(separate(material, image).outputs["Green"], surface.inputs["Specular Roughness"])
        second = material.node_tree.nodes.new("ShaderNodeTexImage")
        second.image = image.image
        second.extension = "CLIP"
        material.node_tree.links.new(separate(material, second).outputs["Blue"], surface.inputs["Base Metalness"])
        refuses(material, "map_orm", "sample it differently", label="an ORM pair sampled differently")
        second.extension = "REPEAT"
        check("map_orm" in adapter.material_parameters(material, scene), "an ORM pair sampled alike is refused")
        second.extension = image.extension = "CLIP"
        packed = adapter.material_parameters(material, scene)
        check(packed["map_orm_wrap_u"] == "border" and packed["map_orm_wrap_v"] == "border", f"the packed map's sampling: {packed}")
        print("defaults: a node at its defaults writes no metadata key; flip_uv_v = False leaves the transform in Blender's UV space; the packed map_orm needs two nodes that sample alike")

    # ---- build_node shows a map's sampling metadata, and material_parameters reads it back ------------------------
    with section("build_node with sampling metadata"):
        meta = dict(params, map_base_color_uv_scale=[2.0, 3.0], map_base_color_uv_rotation=30.0, map_base_color_uv_translation=[0.1, 0.2],
                    map_base_color_wrap_u="clamp", map_base_color_wrap_v="clamp", map_base_color_filter="nearest", map_base_color_projection="uv")
        built = adapter.material_parameters(build_material("Meta", meta, images), scene)
        for key in ("map_base_color_uv_scale", "map_base_color_uv_rotation", "map_base_color_uv_translation", "map_base_color_wrap_u", "map_base_color_wrap_v", "map_base_color_filter"):
            check(same_value(key, built.get(key), meta[key]), f"{key}: built with the node and exported again gives {built.get(key)!r}, expected {meta[key]!r}")
        check("map_base_color_projection" not in built, "the default uv projection was written as a key")
        tree = bpy.data.materials["Meta"].node_tree
        image = next(n for n in tree.nodes if n.bl_idname == "ShaderNodeTexImage" and n.image.name == "albedo.png")
        transform = image.inputs["Vector"].links[0].from_node
        check(image.extension == "EXTEND" and image.interpolation == "Closest", f"build_node's image node: extension {image.extension}, interpolation {image.interpolation}")
        check(transform.bl_idname == "ShaderNodeMapping" and transform.vector_type == "POINT" and transform.inputs["Vector"].links[0].from_node.bl_idname == "ShaderNodeTexCoord",
              f"build_node's transform is not a Mapping node after Texture Coordinate.UV: {transform}")
        for token, blender_token in (("box", "BOX"), ("sphere", "SPHERE"), ("tube", "TUBE")):
            # A projection is Blender's own: shown as the node's projection of Texture Coordinate.Object, no
            # Mapping node and no V flip (the projection carries the V convention), and read back as the token.
            tree = bpy.data.node_groups.new(f"projected {token}", "ShaderNodeTree")
            adapter.build_node(tree, {"map_base_color": "albedo.png", "map_base_color_projection": token}, images)
            image = next(n for n in tree.nodes if n.bl_idname == "ShaderNodeTexImage" and n.image.name == "albedo.png")
            check(image.projection == blender_token, f"build_node showed {token} as projection {image.projection!r}")
            check(image.inputs["Vector"].is_linked and image.inputs["Vector"].links[0].from_node.bl_idname == "ShaderNodeTexCoord"
                  and image.inputs["Vector"].links[0].from_socket.name == "Object", f"build_node's {token} projection does not take Texture Coordinate.Object: {image.inputs['Vector'].links[0].from_node if image.inputs['Vector'].is_linked else None}")
            check(not any(n.bl_idname == "ShaderNodeMapping" for n in tree.nodes), f"build_node put a Mapping node before a {token} projection: {[n.name for n in tree.nodes]}")
            back = adapter.material_parameters(build_material(f"Projected {token}", {"map_base_color": "albedo.png", "map_base_color_projection": token}, images, flip_v=False), scene)
            same_metadata(metadata_of(back), {"projection": token}, f"a {token} projection built with the node and exported again")
            # A projection together with a UV transform is not what Blender does (it transforms the vector before
            # it projects it): refused, naming the key.
            try:
                adapter.build_node(bpy.data.node_groups.new("y", "ShaderNodeTree"), {"map_base_color": "albedo.png", "map_base_color_projection": token, "map_base_color_uv_scale": [2.0, 1.0]}, images)
                raise AssertionError(f"build_node showed {token} with a transform")
            except ConversionError as error:
                refused(str(error), "map_base_color_projection", f"{token!r}", "before it projects", "uv projection")
        try:
            adapter.build_node(bpy.data.node_groups.new("x", "ShaderNodeTree"), {"map_base_color": "albedo.png", "map_base_color_wrap_u": "clamp", "map_base_color_wrap_v": "mirror"}, images)
            raise AssertionError("build_node showed two wrap modes")
        except ConversionError as error:
            refused(str(error), "map_base_color", "wrap_u", "wrap_v", "one extension")
        # flip_v (a mesh imported from an Aether OBJ as it is): the transform, then the V flip - two Mapping nodes.
        flipped = build_material("MetaFlipped", meta, images, flip_v=True).node_tree
        image = next(n for n in flipped.nodes if n.bl_idname == "ShaderNodeTexImage" and n.image.name == "albedo.png")
        last = image.inputs["Vector"].links[0].from_node
        check(tuple(last.inputs["Location"].default_value) == (0.0, 1.0, 0.0) and tuple(last.inputs["Scale"].default_value) == (1.0, -1.0, 1.0) and last.inputs["Vector"].links[0].from_node.bl_idname == "ShaderNodeMapping",
              f"flip_v: the V flip does not follow the transform: {last}")
        # The default build flips V for a mesh imported from an Aether OBJ; on the way back that graph is a transform like
        # any other: Location (0, 1) and Scale (1, -1) fold to the engine's V flip itself.
        back = adapter.material_parameters(build_material("Flipped", {"map_base_color": "albedo.png"}, images, flip_v=True), scene)
        same_metadata(metadata_of(back), {"uv_scale": [1.0, -1.0], "uv_translation": [0.0, 1.0]}, "a V-flipped graph read back")
        print("build_node: a map's transform, wrap and filter are shown in the node graph and read back; a projection is the node's own projection of Texture Coordinate.Object and reads back; a projection with a transform and two wrap modes are refused")


    # A Normal Map node that names a UV layer, or is in the DirectX convention; `base` in either position.
    def normal_graph(name: str) -> tuple:
        material, surface, image = graph(name)
        node = material.node_tree.nodes.new("ShaderNodeNormalMap")
        material.node_tree.links.new(image.outputs["Color"], node.inputs["Color"])
        material.node_tree.links.new(node.outputs["Normal"], surface.inputs[adapter.socket_name("geometry_normal")])
        return material, surface, image, node

    material, surface, image, normal_map = normal_graph("NormalUV")
    normal_map.uv_map = "second"
    refuses(material, "geometry_normal", "'second'", "single UV set", label="a Normal Map node on a named UV layer")
    # The DirectX convention is exact - the green channel is flipped into a new file (through the operator,
    # below) - so it is no refusal of the graph; but the file has to be written somewhere: with textures
    # referenced where they are there is nowhere, which is refused, naming the node and the image.
    material, surface, image, normal_map = normal_graph("NormalDirectX")
    check(normal_map.convention == "OPENGL", f"a new Normal Map node is in the {normal_map.convention} convention")
    normal_map.convention = "DIRECTX"
    in_place = adapter.export_material(material, scene, copy_textures=False)
    check(in_place.status == adapter.REFUSED and in_place.params is None and in_place.textures == [], "a DirectX normal map was exported without a place to write the flipped file")
    refused(in_place.refused[0], "material 'NormalDirectX'", "map_geometry_normal", "Normal Map node", f"{normal_map.name!r}", "DirectX convention", "'orm.png'", "references textures where they are")
    try:
        adapter.material_parameters(material, scene, copy_textures=False)
        raise AssertionError("material_parameters returned a DirectX normal map referenced in place")
    except ConversionError as error:
        check(str(error) == in_place.refused[0], f"material_parameters raises {error!r}, the record says {in_place.refused[0]!r}")
    material, surface, image, normal_map = normal_graph("NormalOriginalBase")
    check(normal_map.base == "DISPLACED", f"a new Normal Map node has base = {normal_map.base!r} (the exporter's reasoning assumes DISPLACED)")
    normal_map.base = "ORIGINAL"
    check("map_geometry_normal" in adapter.material_parameters(material, scene), "base = ORIGINAL was refused although it changes nothing without a displacement graph")

    # Data maps in a colour space; colour maps keep theirs.
    check(all(adapter.map_is_data(key) == (openpbr.default_colorspace(name) == openpbr.DATA)
              for key in openpbr.MAP_SLOTS if (name := openpbr.input_of_map(key)) in openpbr.INPUTS),
          "the exporter's data-map rule is not the table's default colour space")
    check(adapter.map_is_data("map_orm"), "map_orm is a data map")
    material, surface, image = graph("SRGBOrm", "sRGB")
    sep = separate(material, image)
    material.node_tree.links.new(sep.outputs["Green"], surface.inputs["Specular Roughness"])
    material.node_tree.links.new(sep.outputs["Blue"], surface.inputs["Base Metalness"])
    refuses(material, "map_orm", image.image.name, "sRGB", "Non-Color", "data map", label="an sRGB ORM image")
    material, surface, image, normal_map = normal_graph("SRGBNormal")
    image.image.colorspace_settings.name = "sRGB"
    refuses(material, "map_geometry_normal", image.image.name, "data map", label="an sRGB normal map")
    for map_key, socket_name in (("map_specular_roughness", "Specular Roughness"), ("map_geometry_opacity", "Geometry Opacity"),
                                 ("map_emission_luminance", "Emission Luminance"), ("map_coat_weight", "Coat Weight")):
        material, surface, image = graph(f"Linear{map_key}", "Linear Rec.709")
        if map_key == "map_geometry_opacity":
            material.node_tree.links.new(image.outputs["Alpha"], surface.inputs[socket_name])
        else:
            sep = separate(material, image)
            material.node_tree.links.new(sep.outputs["Red"], surface.inputs[socket_name])
        refuses(material, map_key, image.image.name, "Linear Rec.709", "Non-Color", label=f"a linear-colour image on {map_key}")
    material, surface, image = graph("NonColourBase")
    material.node_tree.links.new(image.outputs["Color"], surface.inputs["Base Color"])
    check("map_base_color_colorspace" in adapter.material_parameters(material, scene)
          and adapter.material_parameters(material, scene)["map_base_color_colorspace"] == "data",
          "a colour map does not keep the colour space of its image")
    material, surface, image = graph("SRGBBase", "sRGB")
    material.node_tree.links.new(image.outputs["Color"], surface.inputs["Base Color"])
    check(adapter.material_parameters(material, scene)["map_base_color_colorspace"] == "srgb_rec709_scene", "an sRGB colour map is not exported as sRGB")

    # A map of a length: exact only when one scene unit is the length's OpenPBR unit.
    material, surface, image = graph("LengthMap")
    sep = separate(material, image)
    material.node_tree.links.new(sep.outputs["Red"], surface.inputs["Transmission Depth"])
    refuses(material, "transmission_depth", "scene units", "cm", label="a map of a length in a metre scene")
    scene.unit_settings.scale_length = 0.01
    try:
        check("map_transmission_depth" in adapter.material_parameters(material, scene), "a map of a length is refused in a centimetre scene")
    finally:
        scene.unit_settings.scale_length = 1.0
    material, surface, image = graph("ThinFilmMap")
    sep = separate(material, image)
    material.node_tree.links.new(sep.outputs["Red"], surface.inputs["Thin Film Thickness"])
    refuses(material, "thin_film_thickness", "um", label="a map of the thin film in a metre scene")
    for key, scale, label in (("map_transmission_depth", 1.0, "a length map in a metre scene"), ("map_thin_film_thickness", 1.0, "a thin-film map in a metre scene")):
        try:
            adapter.build_node(bpy.data.node_groups.new("x", "ShaderNodeTree"), {key: "orm.png"}, images, scale_length=scale)
            raise AssertionError(f"{label} was built, although the units differ")
        except ConversionError as error:
            refused(str(error), key, "scene units")
    adapter.build_node(bpy.data.node_groups.new("x", "ShaderNodeTree"), {"map_transmission_depth": "orm.png"}, images, scale_length=0.01)
    adapter.build_node(bpy.data.node_groups.new("x", "ShaderNodeTree"), {"map_thin_film_thickness": "orm.png"}, images, scale_length=1.0e-6)
    print(f"refusals: {REFUSED_GRAPHS} node graphs that are not exact are refused, each naming its node")

    # ---- a material whose surface is not the OpenPBR node is not exported ---------------------
    principled = bpy.data.materials.new("Principled")
    check(principled.node_tree is not None, "a new material has a node tree")
    check(adapter.material_parameters(principled, scene) is None, "a Principled surface must not be exported")
    skipped = adapter.export_material(principled, scene)
    check(skipped.status == adapter.SKIPPED and skipped.node_type == "ShaderNodeBsdfPrincipled" and skipped.node != "",
          f"a Principled surface is skipped, naming its node: {skipped}")
    empty, output = new_material("Unlinked")
    unlinked = adapter.export_material(empty, scene)
    check(unlinked.status == adapter.SKIPPED and unlinked.node == "" and unlinked.node_type == "", f"an unlinked surface is skipped: {unlinked}")
    try:
        adapter.build_node(bpy.data.node_groups.new("x", "ShaderNodeTree"), {"map_geometry_tangent": "t.png"}, images)
        raise AssertionError("a tangent map was built, although Blender's node cannot hold it")
    except ConversionError as error:
        refused(str(error), "map_geometry_tangent")
    print("scope: only the OpenPBR node is exported; a tangent map is refused in the other direction")

    # ---- reroutes between the node and the output --------------------------------------------
    material, surface, _image = graph("Rerouted")
    tree = material.node_tree
    output = next(n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial")
    tree.links.remove(output.inputs["Surface"].links[0])
    first = tree.nodes.new("NodeReroute")
    second = tree.nodes.new("NodeReroute")
    tree.links.new(surface.outputs["BSDF"], first.inputs[0])
    tree.links.new(first.outputs[0], second.inputs[0])
    tree.links.new(second.outputs[0], output.inputs["Surface"])
    found = adapter.surface_node(material)
    check(found is not None and found.bl_idname == adapter.SURFACE_NODE and found.name == surface.name, "a reroute chain hides the OpenPBR node")
    record = adapter.export_material(material, scene)
    check(record.status == adapter.EXPORTED and record.node == surface.name and record.params is not None and "coat_ior" in record.params,
          f"an OpenPBR node behind two reroutes is not exported: {record.status}")
    tree.links.remove(first.inputs[0].links[0])
    legacy = tree.nodes.new("ShaderNodeBsdfPrincipled")
    tree.links.new(legacy.outputs["BSDF"], first.inputs[0])
    check(adapter.surface_node(material) is None, "a Principled node behind reroutes is taken for the OpenPBR node")
    check(adapter.export_material(material, scene).node_type == "ShaderNodeBsdfPrincipled", "the skipped record names the node behind the reroutes")
    print("reroutes: the OpenPBR node is found behind a reroute chain; another shader behind one is still skipped")

    # ---- Blender material settings Aether cannot represent are warnings ----------------------
    material, surface, image = graph("State")
    material.node_tree.links.new(image.outputs["Color"], surface.inputs["Base Color"])
    check(adapter.export_material(material, scene).warnings == [], f"a default material warns: {adapter.export_material(material, scene).warnings}")
    for setting, value, fragments in (
        ("surface_render_method", "BLENDED", ("surface_render_method = 'BLENDED'", "DITHERED", "geometry_opacity")),
        ("use_backface_culling", True, ("use_backface_culling = True", "both sides")),
        ("use_backface_culling_shadow", True, ("use_backface_culling_shadow = True", "shadow")),
        ("use_thickness_from_shadow", True, ("use_thickness_from_shadow = True", "thickness_mode = 'SPHERE'", "no thickness model")),
        ("refraction_depth", 0.5, ("refraction_depth = 0.5", "transmission_depth")),
        ("alpha_threshold", 0.25, ()),  # only read with CLIP, which this build cannot set
        ("displacement_method", "BOTH", ()),  # moves nothing unless a Displacement graph is linked
        ("thickness_mode", "SLAB", ()),
    ):
        setattr(material, setting, value)
        warnings = adapter.export_material(material, scene).warnings
        check(all(any(fragment in warning for warning in warnings) for fragment in fragments),
              f"{setting} = {value!r}: the warnings {warnings} do not name {fragments}")
        check(all(warning.startswith("material 'State': ") for warning in warnings), f"a warning does not name the material: {warnings}")
        if not fragments:
            check(warnings == [], f"{setting} = {value!r} has no effect in Blender and must not warn: {warnings}")
        setattr(material, setting, {"surface_render_method": "DITHERED", "use_backface_culling": False, "use_backface_culling_shadow": False,
                                    "use_thickness_from_shadow": False, "refraction_depth": 0.0, "alpha_threshold": 0.5,
                                    "displacement_method": "BUMP", "thickness_mode": "SPHERE"}[setting])
    check(bpy.data.materials["State"].blend_method != "CLIP", "this build can set blend_method = CLIP; the stub below is then unnecessary")
    stub = SimpleNamespace(surface_render_method="DITHERED", blend_method="CLIP", alpha_threshold=0.25, use_backface_culling=False,
                           use_backface_culling_shadow=False, displacement_method="BUMP", use_thickness_from_shadow=False,
                           thickness_mode="SPHERE", refraction_depth=0.0)
    clipped = adapter._material_state_warnings(stub, "material 'Stub'", [])
    check(len(clipped) == 1 and "blend_method = 'CLIP'" in clipped[0] and "alpha_threshold = 0.25" in clipped[0] and "no threshold" in clipped[0],
          f"a clipped alpha is not reported: {clipped}")

    # ---- a linked Volume / Displacement / Thickness output ----------------------------------
    material, surface, image = graph("Outputs")
    material.node_tree.links.new(image.outputs["Color"], surface.inputs["Base Color"])
    output = next(n for n in material.node_tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial")
    tree = material.node_tree
    volume = tree.nodes.new("ShaderNodeVolumeAbsorption")
    tree.links.new(volume.outputs["Volume"], output.inputs["Volume"])
    record = adapter.export_material(material, scene)
    check(record.status == adapter.EXPORTED and record.ignored_outputs == ["Volume"]
          and record.warnings == ["material 'Outputs': the Volume output of the material output is linked. Aether has no volume graph, it is not exported"],
          f"a linked Volume output is dropped silently: {record.ignored_outputs} {record.warnings}")
    displacement = tree.nodes.new("ShaderNodeDisplacement")
    height = tree.nodes.new("ShaderNodeValue")
    tree.links.new(height.outputs["Value"], displacement.inputs["Height"])
    tree.links.new(displacement.outputs["Displacement"], output.inputs["Displacement"])
    record = adapter.export_material(material, scene)
    check(record.ignored_outputs == ["Volume", "Displacement"] and any("Displacement output" in w and "no displacement graph" in w and "undisplaced normal" in w for w in record.warnings),
          f"a linked Displacement output is dropped silently: {record.ignored_outputs} {record.warnings}")
    material.displacement_method = "BOTH"
    record = adapter.export_material(material, scene)
    check(any("displacement_method = 'BOTH'" in w and "no displacement" in w for w in record.warnings), f"a displacement method is not reported: {record.warnings}")
    material.displacement_method = "BUMP"
    tree.links.new(height.outputs["Value"], output.inputs["Thickness"])
    record = adapter.export_material(material, scene)
    check(record.ignored_outputs == ["Volume", "Displacement", "Thickness"] and any("Thickness output" in w and "no thickness graph" in w for w in record.warnings),
          f"a linked Thickness output is dropped silently: {record.ignored_outputs} {record.warnings}")
    print("reported: material settings Aether cannot represent and linked Volume/Displacement/Thickness outputs are warnings that name the material")

    # ---- a material's description and tags --------------------------------------------------
    material, surface, image = graph("Described")
    material.node_tree.links.new(image.outputs["Color"], surface.inputs["Base Color"])
    material["description"] = "  Painted metal  "
    material["tags"] = "hero, red"
    record = adapter.export_material(material, scene)
    check(record.description == "Painted metal" and record.tags == ["hero", "red"], f"the material's custom properties: {record.description!r} {record.tags}")
    check("description" not in record.params and "tags" not in record.params, "the description or the tags leaked into the parameter table")
    material["tags"] = ["a", "b"]
    check(adapter.export_material(material, scene).tags == ["a", "b"], "a list of tags is not read")
    del material["description"], material["tags"]
    record = adapter.export_material(material, scene)
    check(record.description == "" and record.tags == [], f"without the properties: {record.description!r} {record.tags}")

print(f"blender_to_aether OpenPBR materials: {CHECKS} checks passed")

# ---- through the exporter: the operator writes the library and the scene references it ---------
b2a = sys.modules.get("blender_to_aether")
if b2a is None:
    import blender_to_aether as b2a
b2a.register()
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene


def export(path: Path, **options):
    console = io.StringIO()
    with contextlib.redirect_stdout(console):
        result = bpy.ops.export.aether_scene(filepath=str(path), include_camera=False, include_lights=False,
                                             render_reference="preview", tonemap_reference="hable", **options)
    return result, console.getvalue()


with tempfile.TemporaryDirectory() as temp_dir:
    temp = Path(temp_dir)
    source = temp / "source"
    source.mkdir()
    for name in ("albedo", "orm"):
        write_image(source, name)
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    paint = build_material("Paint", {"base_color": [0.2, 0.4, 0.6], "map_base_color": "albedo.png", "map_base_color_colorspace": "srgb_rec709_scene", "map_orm": "orm.png"}, source)
    cube.data.materials.append(paint)
    plain = bpy.data.materials.new("SuppliedElsewhere")
    cube.data.materials.append(plain)
    out = temp / "out"
    out.mkdir()
    result, console = export(out / "cube.scene.toml", material_libraries="hand.materials.toml")
    check(result == {"FINISHED"}, f"the export did not finish: {result}")
    check("Aether export: material" not in console, f"a default material warned: {console}")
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

    # The report: every material looked at, with its status and its maps.
    report_path = out / "cube.scene.materials.report.json"
    check(report_path.is_file(), "no materials report was written")
    report_text = report_path.read_text(encoding="utf-8")
    report = json.loads(report_text)
    check(json.dumps(report, indent=2, sort_keys=True) + "\n" == report_text, "the report is not written with sorted keys and one style")
    check(report["generator"] == f"blender_to_aether/{'.'.join(str(part) for part in b2a.bl_info['version'])}" and report["material_model"] == "OpenPBR Surface 1.1.2"
          and report["blender"] == f"{bpy.app.version_string} ({bpy.app.build_hash.decode()})" and report["scene"] == "cube.scene.toml"
          and report["library"] == "cube.scene.materials.toml", f"the report header: {report}")
    check([entry["name"] for entry in report["materials"]] == ["Paint"], f"the report lists materials no face uses: {report['materials']}")
    entry = report["materials"][0]
    check(entry["status"] == "exported" and entry["node"] == next(n.name for n in paint.node_tree.nodes if n.bl_idname == adapter.SURFACE_NODE)
          and entry["node_type"] == adapter.SURFACE_NODE and "warnings" not in entry and "ignored_outputs" not in entry and "refused" not in entry,
          f"the Paint entry: {entry}")
    check(entry["textures"] == [
        {"map": "map_base_color", "image": "albedo.png", "source": (source / "albedo.png").as_posix(), "path": "textures/albedo.png", "colorspace": "srgb_rec709_scene"},
        {"map": "map_orm", "image": "orm.png", "source": (source / "orm.png").as_posix(), "path": "textures/orm.png", "colorspace": "data"},
    ], f"the maps of Paint: {entry['textures']}")
    before = report_text
    check(export(out / "cube.scene.toml", material_libraries="hand.materials.toml")[0] == {"FINISHED"} and report_path.read_text(encoding="utf-8") == before,
          "the same scene does not give the same report")

    # A material's description and tags are written, by the shared library writer, at the head of its table.
    paint["description"] = "Blue paint"
    paint["tags"] = "hero, blue"
    check(export(out / "cube.scene.toml")[0] == {"FINISHED"}, "the export with a described material did not finish")
    library = tomllib.loads((out / "cube.scene.materials.toml").read_text())
    check(library["Paint"]["description"] == "Blue paint" and library["Paint"].get("tags") == ["hero", "blue"], f"the description and tags of Paint: {library['Paint'].get('description')!r} {library['Paint'].get('tags')!r}")
    check(library["Paint"]["map_orm"] == "textures/orm.png" and library["Paint"]["specular_ior"] == 1.5, "the description changed the parameters")
    entry = json.loads(report_path.read_text(encoding="utf-8"))["materials"][0]
    check(entry["description"] == "Blue paint" and entry["tags"] == ["hero", "blue"], f"the report's description and tags: {entry}")
    paint_text = (out / "cube.scene.materials.toml").read_text()
    positions = [paint_text.find(token) for token in ("[Paint]\ndescription = ", "tags = ", "base_weight")]
    check(-1 not in positions and positions == sorted(positions) and len(set(positions)) == len(positions), f"the description and the tags are not written at the head of the table: {positions}")
    openpbr.validate_parameters(library["Paint"], "Paint")
    # The exporter has no library writer of its own: its file is what the shared writer writes from the same tables.
    shared = out / "shared.materials.toml"
    openpbr.write_material_library(shared, {"Paint": library["Paint"]})
    check(shared.read_bytes() == (out / "cube.scene.materials.toml").read_bytes(), "the exporter's library differs from the shared writer's")
    check(not hasattr(b2a, "_write_material_library"), "the exporter still has a library writer of its own")
    paint["tags"] = ["a", "b"]
    check(export(out / "cube.scene.toml")[0] == {"FINISHED"} and tomllib.loads((out / "cube.scene.materials.toml").read_text())["Paint"].get("tags") == ["a", "b"], "a list of tags is not written")
    del paint["description"], paint["tags"]

    # Material settings Aether cannot represent: a warning in the console and in the report.
    paint.surface_render_method = "BLENDED"
    paint.use_backface_culling = True
    result, console = export(out / "cube.scene.toml")
    check(result == {"FINISHED"}, f"the export with a blended material did not finish: {result}")
    check("Aether export: material 'Paint': surface_render_method = 'BLENDED'" in console and "Aether export: material 'Paint': use_backface_culling = True" in console,
          f"the console warnings: {console}")
    entry = json.loads(report_path.read_text(encoding="utf-8"))["materials"][0]
    check(len(entry["warnings"]) == 2 and all(w.startswith("material 'Paint': ") for w in entry["warnings"]), f"the report's warnings: {entry.get('warnings')}")
    check(tomllib.loads((out / "cube.scene.materials.toml").read_text())["Paint"]["geometry_opacity"] == 1.0, "a warning changed the parameters")
    paint.surface_render_method = "DITHERED"
    paint.use_backface_culling = False
    volume = paint.node_tree.nodes.new("ShaderNodeVolumeAbsorption")
    paint.node_tree.links.new(volume.outputs["Volume"], next(n for n in paint.node_tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial").inputs["Volume"])
    result, console = export(out / "cube.scene.toml")
    entry = json.loads(report_path.read_text(encoding="utf-8"))["materials"][0]
    check("Aether export: material 'Paint': the Volume output of the material output is linked" in console and entry["ignored_outputs"] == ["Volume"],
          f"a linked Volume output is not reported: {console} {entry.get('ignored_outputs')}")

    # Switched off, or no OpenPBR material: nothing is written and nothing is referenced.
    result, console = export(out / "off.scene.toml", export_materials=False)
    check(result == {"FINISHED"} and not (out / "off.scene.materials.toml").exists(), "a library was written although the export was off")
    check(not (out / "off.scene.materials.report.json").exists(), "a report was written although the export was off")
    off = tomllib.loads((out / "off.scene.toml").read_text())
    check(off.get("material_libraries", []) == [], f"libraries referenced although the export was off: {off.get('material_libraries')}")

    # An inexact graph on a used slot cancels the export before the scene and the library are
    # written; the report is written first and names the material, the node and the setting.
    cube.data.materials.clear()
    cube.data.materials.append(broken_material("Broken", source))
    try:
        export(out / "broken.scene.toml")
        raise AssertionError("the export finished although a graph is not exact")
    except RuntimeError as error:  # Blender hands an operator's ERROR report to the caller
        refused(str(error), "Broken", "Image Texture", "color_mapping.brightness/contrast/saturation", "no exact Aether equivalent")
    check(not (out / "broken.scene.toml").exists() and not (out / "broken.scene.materials.toml").exists(),
          "files were written although the export stopped")
    report = json.loads((out / "broken.scene.materials.report.json").read_text(encoding="utf-8"))
    check(report["library"] is None and [(e["name"], e["status"]) for e in report["materials"]] == [("Broken", "refused")]
          and "color_mapping.brightness/contrast/saturation" in report["materials"][0]["refused"][0] and "textures" not in report["materials"][0],
          f"the report of a stopped export: {report['materials']}")
    try:
        b2a._export_openpbr_materials([cube], bpy.context.scene, out / "broken.scene.toml")
        raise AssertionError("the helper exported an inexact graph")
    except ConversionError as error:
        refused(str(error), "Broken", "Image Texture", "color_mapping.brightness/contrast/saturation", "no exact Aether equivalent")

    # Only the slots faces use are inspected: a broken graph on a slot no face uses is neither
    # exported nor a reason to stop; a face on that slot makes it one.
    bpy.data.objects.remove(cube, do_unlink=True)
    bpy.ops.mesh.primitive_cube_add()
    multi = bpy.context.object
    multi.data.materials.append(build_material("Used", {"base_color": [0.1, 0.2, 0.3], "map_base_color": "albedo.png"}, source))
    multi.data.materials.append(broken_material("Unused", source))
    multi.data.materials.append(None)
    for polygon in multi.data.polygons:
        polygon.material_index = 2  # the empty slot: unbound, the OBJ binds it to openpbr_default
    multi.data.polygons[0].material_index = 0
    multi.data.polygons[1].material_index = 5  # out of range: unbound as well
    result, console = export(out / "multi.scene.toml", material_libraries="")
    check(result == {"FINISHED"}, f"a broken unused slot stopped the export: {result}")
    check("Unused" not in console, f"the unused slot is reported: {console}")
    report = json.loads((out / "multi.scene.materials.report.json").read_text(encoding="utf-8"))
    check([entry["name"] for entry in report["materials"]] == ["Used"], f"the report lists more than the used slots: {report['materials']}")
    library = tomllib.loads((out / "multi.scene.materials.toml").read_text())
    check(set(library) == {"model", "colorspace", "Used"}, f"an unused slot was written: {sorted(library)}")
    multi.data.polygons[2].material_index = 1
    try:
        export(out / "multi2.scene.toml", material_libraries="")
        raise AssertionError("the export finished although a used slot's graph is not exact")
    except RuntimeError as error:
        refused(str(error), "Unused", "Image Texture", "color_mapping.brightness/contrast/saturation", "no exact Aether equivalent")
    check(not (out / "multi2.scene.toml").exists(), "the scene was written although the export stopped")
    report = json.loads((out / "multi2.scene.materials.report.json").read_text(encoding="utf-8"))
    check(sorted((entry["name"], entry["status"]) for entry in report["materials"]) == [("Unused", "refused"), ("Used", "exported")]
          and report["library"] is None and not (out / "multi2.scene.materials.toml").exists(),
          f"the report of a stopped export with a used good slot: {report['materials']} library {report['library']}")

    # An object-linked slot counts with the material the object renders with, not the mesh's, and a
    # property a script set on the material is read from the material, not from a stale evaluated copy.
    override = build_material("Override", {"base_color": [0.3, 0.3, 0.3], "map_base_color": "albedo.png"}, source)
    override["description"] = "Set on the object"
    multi.material_slots[1].link = "OBJECT"
    multi.material_slots[1].material = override
    check(multi.data.materials[1].name == "Unused" and multi.material_slots[1].material.name == "Override", "the object-linked slot was not set")
    result, console = export(out / "linked.scene.toml", material_libraries="")
    check(result == {"FINISHED"} and "Unused" not in console, f"an object-linked slot's mesh material stopped the export: {result} {console}")
    library = tomllib.loads((out / "linked.scene.materials.toml").read_text())
    check(set(library) == {"model", "colorspace", "Used", "Override"} and library["Override"]["description"] == "Set on the object",
          f"the object-linked slot's material: {sorted(library)} {library.get('Override', {}).get('description')!r}")

    # A material another shader feeds, or nothing, is skipped and reported as such.
    multi.data.materials.clear()
    multi.data.materials.append(plain)
    unlinked = bpy.data.materials.new("NothingFeedsIt")
    for link in list(next(n for n in unlinked.node_tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial").inputs["Surface"].links):
        unlinked.node_tree.links.remove(link)
    multi.data.materials.append(unlinked)
    for polygon in multi.data.polygons:
        polygon.material_index = 0 if polygon.index < 3 else 1
    result, console = export(out / "skipped.scene.toml", material_libraries="")
    check(result == {"FINISHED"} and not (out / "skipped.scene.materials.toml").exists(), "a library was written for a scene without an OpenPBR material")
    check("Aether export: material" not in console, f"a skipped material warned: {console}")
    report = json.loads((out / "skipped.scene.materials.report.json").read_text(encoding="utf-8"))
    check([(entry["name"], entry["status"], entry["node_type"]) for entry in report["materials"]]
          == [("SuppliedElsewhere", "skipped-non-openpbr", "ShaderNodeBsdfPrincipled"), ("NothingFeedsIt", "skipped-non-openpbr", "")],
          f"the report of skipped materials: {report['materials']}")
    check(report["library"] is None, f"a library is named although none was written: {report['library']}")

    # ---- every sampling setting through the real operator: the library, the report and the console --------------
    for obj in list(bpy.data.objects):  # the scene of the blocks above: only the cube below exports here
        bpy.data.objects.remove(obj, do_unlink=True)
    bpy.ops.mesh.primitive_cube_add()
    sampled_cube = bpy.context.object

    def exported_as(name):
        """Export `name>.scene.toml` through the operator: (the material's table, its report entry, the console)."""
        result, console = export(out / f"{name}.scene.toml")
        check(result == {"FINISHED"}, f"the export of {name} did not finish: {result}")
        library = tomllib.loads((out / f"{name}.scene.materials.toml").read_text())
        report = json.loads((out / f"{name}.scene.materials.report.json").read_text(encoding="utf-8"))
        check([entry["name"] for entry in report["materials"]] == [name] and report["library"] == f"{name}.scene.materials.toml",
              f"the report of {name}: {report['materials']}")
        return library[name], report["materials"][0], console

    def bind_alone(material):
        sampled_cube.data.materials.clear()
        sampled_cube.data.materials.append(material)

    def approximation_lines(console, name):
        """The console lines that report an approximation (the operator's `Warning:` report echoes them)."""
        return [line for line in console.splitlines() if line.startswith("Aether export: ") and "approximation: " in line]

    for label in EXPORTED_CASES:
        with section(f"through the operator: {label}"):
            setup, keys, approximations, _fragments = CASES[label]
            name = f"E2 {label}"
            material, _surface, image = image_material(name, source / "albedo.png")
            setup(material, image)
            bind_alone(material)
            table, entry, console = exported_as(name)
            same_metadata(metadata_of(table), keys, f"the operator: {label}")
            texture = next(t for t in entry["textures"] if t["map"] == "map_base_color")
            check(texture.get("metadata", {}) == keys, f"{label}: the report's metadata {texture.get('metadata')}, expected {keys}")
            check(all(not key.startswith("map_base_color_") or key == "map_base_color_colorspace" or key[len("map_base_color_"):] in keys for key in table),
                  f"{label}: a metadata key the case does not expect: {[key for key in table if key.startswith('map_base_color_')]}")
            lines = approximation_lines(console, name)
            if approximations:
                check(len(texture.get("approximations", [])) == approximations and len(lines) == approximations
                      and all(line.startswith(f"Aether export: material '{name}': map_base_color: approximation: ") for line in lines),
                      f"{label}: the console and the report on the approximation: {console} {texture}")
                check(texture["approximations"] == [line.split("approximation: ", 1)[1] for line in lines], f"{label}: the report's approximations are not the console lines': {texture['approximations']} {lines}")
                check("warnings" not in entry, f"{label}: an approximation is a warning in the report: {entry}")
            else:
                check("approximations" not in texture and not lines and "Aether export: material" not in console, f"{label}: a reported approximation: {console} {texture}")
            # The library the operator wrote is what the shared writer writes from the same table, byte for byte.
            shared = out / "shared.materials.toml"
            openpbr.write_material_library(shared, {name: table})
            check(shared.read_bytes() == (out / f"{name}.scene.materials.toml").read_bytes(), f"{label}: the operator's library differs from the shared writer's")
    for label in REFUSED_CASES:
        with section(f"through the operator, refused: {label}"):
            setup, _keys, _approximations, fragments = CASES[label]
            name = f"E2 refused {label}"
            material, _surface, image = image_material(name, source / "albedo.png")
            setup(material, image)
            bind_alone(material)
            try:
                export(out / f"{name}.scene.toml")
                raise AssertionError(f"the export finished although {label}")
            except RuntimeError as error:  # Blender hands an operator's ERROR report to the caller
                refused(str(error), name, *fragments)
            check(not (out / f"{name}.scene.toml").exists() and not (out / f"{name}.scene.materials.toml").exists(), f"{label}: files were written although the export stopped")
            report = json.loads((out / f"{name}.scene.materials.report.json").read_text(encoding="utf-8"))
            check([(e["name"], e["status"]) for e in report["materials"]] == [(name, "refused")] and report["library"] is None and "textures" not in report["materials"][0],
                  f"{label}: the report of the stopped export: {report['materials']}")
            refused(report["materials"][0]["refused"][0], *fragments)
    print(f"sampling through the operator: {len(EXPORTED_CASES)} settings exported with their keys, their report entries and their console lines, {len(REFUSED_CASES)} refused with the scene and the library unwritten")

    # The default node: the library carries no metadata key, and is the shared writer's file.
    with section("through the operator: a default node writes no metadata key"):
        material, _surface, image = image_material("E2 default", source / "albedo.png")
        bind_alone(material)
        table, entry, console = exported_as("E2 default")
        check([key for key in table if key.startswith("map_base_color_")] == ["map_base_color_colorspace"], f"a default node wrote metadata keys: {table}")
        check("metadata" not in entry["textures"][0] and "approximations" not in entry["textures"][0] and not approximation_lines(console, "E2 default"), f"a default node: {entry['textures'][0]} {console}")
        shared = out / "shared.materials.toml"
        openpbr.write_material_library(shared, {"E2 default": table})
        check(shared.read_bytes() == (out / "E2 default.scene.materials.toml").read_bytes(), "the default library is not the shared writer's")

    # The OBJ carries the UV layer Blender renders with: the active render one, not the one Blender's OBJ exporter
    # picks when it is not the active one. Measured above: with 'A' active and 'B' the active render layer, the OBJ holds B.
    with section("the OBJ carries the active render UV layer; a UV Map node naming it is the uv projection"):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        mesh = bpy.data.meshes.new("two layers")
        mesh.from_pydata([(-1.0, -1.0, 0.0), (1.0, -1.0, 0.0), (1.0, 1.0, 0.0), (-1.0, 1.0, 0.0)], [], [(0, 1, 2, 3)])
        layer_a = mesh.uv_layers.new(name="A")
        layer_b = mesh.uv_layers.new(name="B")
        for layer, value in ((layer_a, 0.25), (layer_b, 0.625)):
            for loop in layer.data:
                loop.uv = (value, value)
        plane = bpy.data.objects.new("TwoLayers", mesh)
        bpy.context.scene.collection.objects.link(plane)
        mesh.uv_layers.active = layer_a
        layer_a.active_render = False
        layer_b.active_render = True
        material, _surface, image = image_material("E2 named layer", source / "albedo.png")
        uv = material.node_tree.nodes.new("ShaderNodeUVMap")
        uv.uv_map = "B"
        material.node_tree.links.new(uv.outputs["UV"], image.inputs["Vector"])
        mesh.materials.append(material)
        check(mesh.uv_layers.active.name == "A" and [layer.name for layer in mesh.uv_layers if layer.active_render] == ["B"], "the fixture: A active, B the active render layer")
        table, entry, console = exported_as("E2 named layer")
        vt = [line.split()[1:] for line in (out / "TwoLayers.obj").read_text().splitlines() if line.startswith("vt ")]
        check(vt and all(float(u) == 0.625 and float(v) == 0.375 for u, v in vt), f"the OBJ does not carry the active render layer B: {vt}")
        check(mesh.uv_layers.active.name == "A", "the export left the active UV layer changed")
        check(metadata_of(table) == {}, f"a UV Map node naming the exported layer wrote keys: {metadata_of(table)}")
        uv.uv_map = "A"
        try:
            export(out / "E2 other layer.scene.toml")
            raise AssertionError("a UV Map node naming the layer the OBJ does not carry was exported")
        except RuntimeError as error:
            refused(str(error), "UV Map node", f"'{uv.name}'", "'A'", "'B'", "active render UV layer")
        report = json.loads((out / "E2 other layer.scene.materials.report.json").read_text(encoding="utf-8"))
        check([(e["name"], e["status"]) for e in report["materials"]] == [("E2 named layer", "refused")] and "'B'" in report["materials"][0]["refused"][0], f"the report: {report['materials']}")
        uv.uv_map = ""
        exported_as("E2 named layer")
        check(next(line.split()[1:] for line in (out / "TwoLayers.obj").read_text().splitlines() if line.startswith("vt ")) == ["0.625000", "0.375"], "an empty UV Map node changed the OBJ")
        print("UV layers: the OBJ carries the active render layer (measured: Blender's OBJ exporter alone would write the active one); a UV Map node naming it exports, naming the other layer is refused with both names")



# ---- DirectX normal maps through the operator: flipped exactly, or refused ---------------------------------
# A Normal Map node in the DirectX convention exports. The exporter writes the image again with its green
# channel flipped into textures/<stem>_opengl.<ext>, and that file is judged here by decoding it with the
# codecs above - never by asking Blender whether it is right. Negative controls: the same image in the OpenGL
# convention is copied byte for byte with no conversion recorded; a 16-bit PNG, which Blender's writer does
# not keep in this build, is refused and leaves nothing behind.
with tempfile.TemporaryDirectory() as temp_dir:
    temp = Path(temp_dir)
    source = temp / "source"
    source.mkdir()
    WIDTH, HEIGHT = 5, 3
    # Known values: the extremes first (0, 255, 1, 254, 128 on every channel), then a full-period sequence.
    RGBA8 = [(0, 0, 0, 0), (255, 255, 255, 255), (128, 255, 1, 7), (1, 0, 254, 128), (254, 254, 2, 200)]
    RGBA8 += [tuple((i * 61 + c * 37 + 13) & 255 for c in range(4)) for i in range(WIDTH * HEIGHT - len(RGBA8))]
    WORDS16 = [(0, 0, 0, 0), (65535, 65535, 65535, 65535), (32768, 1, 65534, 7), (1, 32767, 65533, 32768), (65534, 65534, 2, 45311)]
    WORDS16 += [tuple((i * 40503 + c * 12289 + 17) & 65535 for c in range(4)) for i in range(WIDTH * HEIGHT - len(WORDS16))]
    FLOAT32 = [(0.0, 0.0, 0.0, 0.0), (1.0, 1.0, 1.0, 1.0), (0.1, 0.25, 0.975, 0.5), (0.3333333333, 0.1234567, 0.0000123, 0.3333333333),
               (2.0, 1.5, 3.0, 0.5), (0.5, 0.999, 0.0001, 0.0), (0.00006103515625, 0.0625, 0.9375, 0.0625), (0.7, 0.2, 0.3, 0.4)]
    FLOAT32 += [tuple((i * 7919 + c * 104729) % 10007 / 10007 for c in range(4)) for i in range(WIDTH * HEIGHT - len(FLOAT32))]
    HALF = [tuple(float(np.float16(value)) for value in pixel) for pixel in FLOAT32]

    def same_floats(got, want) -> bool:
        return np.array_equal(np.array(got, dtype=np.float32).reshape(-1, 4), np.array(want, dtype=np.float32).reshape(-1, 4))

    write_png(source / "normal_dx.png", WIDTH, HEIGHT, RGBA8, 8)
    write_png(source / "normal_gl.png", WIDTH, HEIGHT, RGBA8, 8)  # the same bytes: the OpenGL control
    write_png(source / "normal16.png", WIDTH, HEIGHT, WORDS16, 16)
    write_exr(source / "normal32.exr", WIDTH, HEIGHT, FLOAT32)
    write_exr(source / "normal16f.exr", WIDTH, HEIGHT, HALF, half=True)
    check(read_png(source / "normal_dx.png") == (RGBA8, 8, 6) and read_png(source / "normal16.png") == (WORDS16, 16, 6), "the PNG writer and reader disagree")
    check(same_floats(read_exr(source / "normal32.exr")[0], FLOAT32) and same_floats(read_exr(source / "normal16f.exr")[0], HALF)
          and read_exr(source / "normal16f.exr")[1] == {"A": 1, "B": 1, "G": 1, "R": 1}, "the EXR writer and reader disagree")

    def normal_material(name, filename, convention, socket="geometry_normal"):
        material, output = new_material(name)
        surface = material.node_tree.nodes.new(adapter.SURFACE_NODE)
        material.node_tree.links.new(surface.outputs["BSDF"], output.inputs["Surface"])
        texture = material.node_tree.nodes.new("ShaderNodeTexImage")
        texture.image = bpy.data.images.load(str(source / filename), check_existing=True)
        texture.image.colorspace_settings.name = "Non-Color"
        normal_map = material.node_tree.nodes.new("ShaderNodeNormalMap")
        normal_map.convention = convention
        material.node_tree.links.new(texture.outputs["Color"], normal_map.inputs["Color"])
        material.node_tree.links.new(normal_map.outputs["Normal"], surface.inputs[adapter.socket_name(socket)])
        return material, normal_map

    for obj in list(bpy.data.objects):  # the scene of the blocks above: only this cube exports here
        bpy.data.objects.remove(obj, do_unlink=True)
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    out = temp / "out"
    out.mkdir()

    def bind(material):
        cube.data.materials.clear()
        cube.data.materials.append(material)

    def exported(name):
        """Export `name`.scene.toml through the operator: (the material's table, its report entry, the console)."""
        result, console = export(out / f"{name}.scene.toml")
        check(result == {"FINISHED"}, f"the export of {name} did not finish: {result}")
        library = tomllib.loads((out / f"{name}.scene.materials.toml").read_text())
        report = json.loads((out / f"{name}.scene.materials.report.json").read_text(encoding="utf-8"))
        check([entry["name"] for entry in report["materials"]] == [name] and report["library"] == f"{name}.scene.materials.toml",
              f"the report of {name}: {report['materials']}")
        return library[name], report["materials"][0], console

    def conversion_lines(console):
        return [line for line in console.splitlines() if line.startswith("Aether export: ") and "green channel was flipped" in line]

    # (a) An 8-bit PNG in Non-Color, DirectX: the library references the converted file, and that file is
    #     the source with G -> 255 - G, pixel for pixel; red, blue and alpha are byte-identical.
    directx, normal_map = normal_material("DirectX", "normal_dx.png", "DIRECTX")
    check(bpy.data.images["normal_dx.png"].is_float is False and bpy.data.images["normal_dx.png"].depth == 32, "an 8-bit PNG is not a byte image here")
    bind(directx)
    source_bytes = (source / "normal_dx.png").read_bytes()
    table, entry, console = exported("DirectX")
    check(table["map_geometry_normal"] == "textures/normal_dx_opengl.png" and table["map_geometry_normal_colorspace"] == "data",
          f"the library does not reference the converted file: {table.get('map_geometry_normal')!r}")
    converted = out / "textures" / "normal_dx_opengl.png"
    check(converted.is_file() and not (out / "textures" / "normal_dx.png").exists(), "the converted file is missing, or the DirectX file was copied as it is")
    pixels, depth, color_type = read_png(converted)
    check(depth == 8 and color_type == 6 and len(pixels) == WIDTH * HEIGHT, f"the converted file: {depth}-bit, colour type {color_type}, {len(pixels)} pixels")
    changed = [sum(p[c] != q[c] for p, q in zip(pixels, RGBA8)) for c in (0, 2, 3)]
    check(changed == [0, 0, 0], f"red, blue or alpha differ from the source in {changed} of {len(pixels)} pixels")
    green = sum(p[1] != 255 - q[1] for p, q in zip(pixels, RGBA8))
    check(green == 0, f"green is not 255 - G0 in {green} of {len(pixels)} pixels")
    check((source / "normal_dx.png").read_bytes() == source_bytes, "the source file was modified")
    buffer = np.empty(WIDTH * HEIGHT * 4, dtype=np.float32)
    bpy.data.images["normal_dx.png"].pixels.foreach_get(buffer)
    check(np.array_equal(np.rint(buffer.reshape(HEIGHT, WIDTH, 4) * 255.0), np.array(RGBA8, dtype=np.float32).reshape(HEIGHT, WIDTH, 4)[::-1]),
          "the exporter modified Blender's image instead of a copy")
    # One console line per converted image, and the conversion in the report of the material, per texture.
    notice = (f"Aether export: material 'DirectX': map_geometry_normal: the image 'normal_dx.png' is read in the DirectX convention by the "
              f"Normal Map node {normal_map.name!r}; its green channel was flipped into textures/normal_dx_opengl.png, the OpenGL convention Aether reads")
    check(conversion_lines(console) == [notice], f"one console line per converted image: {console}")
    record = {
        "source": (source / "normal_dx.png").as_posix(),
        "target": "textures/normal_dx_opengl.png",
        "reason": f"the Normal Map node {normal_map.name!r} reads the image in the DirectX convention, with the green channel pointing down; "
                  "Aether reads a normal map in the OpenGL convention, so the green channel was flipped (g' = 1 - g) and red, blue and alpha kept",
    }
    check(entry["textures"] == [{"map": "map_geometry_normal", "image": "normal_dx.png", "source": (source / "normal_dx.png").as_posix(),
                                 "path": "textures/normal_dx_opengl.png", "colorspace": "data", "conversion": record}],
          f"the report's texture with its conversion: {entry['textures']}")
    check(entry["status"] == "exported" and "warnings" not in entry and "refused" not in entry, f"the report entry: {entry}")
    check(notice.split(": ", 1)[1] not in entry.get("warnings", []), "the conversion is a notice, not a warning")
    # The same scene gives the same report, and the converted file is reused, not rewritten.
    report_before, file_before = (out / "DirectX.scene.materials.report.json").read_text(encoding="utf-8"), converted.read_bytes()
    exported("DirectX")
    check((out / "DirectX.scene.materials.report.json").read_text(encoding="utf-8") == report_before and converted.read_bytes() == file_before,
          "a second export changed the report or the converted file")

    # (b) The control: the same bytes in the OpenGL convention are copied byte-identical, no conversion.
    opengl, _node = normal_material("OpenGL", "normal_gl.png", "OPENGL")
    bind(opengl)
    table, entry, console = exported("OpenGL")
    check(table["map_geometry_normal"] == "textures/normal_gl.png", f"an OpenGL normal map is not copied under its own name: {table.get('map_geometry_normal')!r}")
    copied, original = (out / "textures" / "normal_gl.png").read_bytes(), (source / "normal_gl.png").read_bytes()
    check(copied == original and hashlib.sha256(copied).hexdigest() == hashlib.sha256(original).hexdigest(), "the OpenGL copy is not byte-identical (SHA-256)")
    check("conversion" not in entry["textures"][0] and not conversion_lines(console) and not (out / "textures" / "normal_gl_opengl.png").exists(),
          f"an OpenGL normal map was converted: {entry['textures']} {console}")

    # The coat normal goes through the same conversion; the file of the first conversion is reused.
    coat, coat_map = normal_material("CoatDirectX", "normal_dx.png", "DIRECTX", socket="geometry_coat_normal")
    bind(coat)
    table, entry, console = exported("CoatDirectX")
    check(table["map_geometry_coat_normal"] == "textures/normal_dx_opengl.png" and "map_geometry_normal" not in table
          and entry["textures"][0]["map"] == "map_geometry_coat_normal" and entry["textures"][0]["conversion"]["target"] == "textures/normal_dx_opengl.png",
          f"the coat normal map: {entry['textures']}")
    check(len(conversion_lines(console)) == 1 and conversion_lines(console)[0].startswith("Aether export: material 'CoatDirectX': map_geometry_coat_normal: "),
          f"the console line of the coat normal map: {console}")

    # An 8-bit PNG without an alpha channel keeps its colour type: the converted file is RGB as well, with
    # the same red and blue and 255 - green.
    write_png(source / "normal_rgb.png", WIDTH, HEIGHT, RGBA8, 8, color_type=2)
    rgb, _node = normal_material("Rgb8", "normal_rgb.png", "DIRECTX")
    bind(rgb)
    table, entry, console = exported("Rgb8")
    pixels, depth, color_type = read_png(out / "textures" / "normal_rgb_opengl.png")
    want_rgb = [(r, 255 - g, b, 255) for r, g, b, a in RGBA8]
    check(table["map_geometry_normal"] == "textures/normal_rgb_opengl.png" and (depth, color_type) == (8, 2)
          and pixels == want_rgb, f"an RGB 8-bit PNG: {depth}-bit colour type {color_type}, {sum(p != q for p, q in zip(pixels, want_rgb))} of {len(pixels)} pixels differ")

    # An image packed into the .blend is converted the same way; the file is named after the image.
    packed_image = bpy.data.images["normal_dx.png"]
    packed_image.name = "PackedNormal"
    packed_image.pack()
    packed, _node = normal_material("Packed", "normal_gl.png", "DIRECTX")
    next(node for node in packed.node_tree.nodes if node.bl_idname == "ShaderNodeTexImage").image = packed_image
    bind(packed)
    table, entry, console = exported("Packed")
    pixels, depth, _color_type = read_png(out / "textures" / "PackedNormal_opengl.png")
    check(table["map_geometry_normal"] == "textures/PackedNormal_opengl.png" and (depth, pixels) == (8, [(r, 255 - g, b, a) for r, g, b, a in RGBA8]),
          f"the conversion of a packed image: {table.get('map_geometry_normal')!r}, {depth}-bit")
    check(entry["textures"][0]["source"] == "packed" and entry["textures"][0]["conversion"] == {
        "source": "packed", "target": "textures/PackedNormal_opengl.png",
        "reason": f"the Normal Map node {_node.name!r} reads the image in the DirectX convention, with the green channel pointing down; Aether reads a normal map "
                  "in the OpenGL convention, so the green channel was flipped (g' = 1 - g) and red, blue and alpha kept"},
          f"the report of the packed image: {entry['textures']}")

    # (c) A 16-bit PNG. Blender loads it as a float buffer; whether its writer keeps the values is measured
    #     here with the exporter's own writer, so the case follows the build: converted exactly, or refused.
    sixteen, _node = normal_material("Sixteen", "normal16.png", "DIRECTX")
    image16 = bpy.data.images["normal16.png"]
    check(image16.is_float, f"this build loads a 16-bit PNG as a {'float' if image16.is_float else 'byte'} buffer; the case assumes a float buffer")
    probe = temp / "probe16.png"
    copy = image16.copy()
    try:
        buffer = np.empty(WIDTH * HEIGHT * 4, dtype=np.float32)
        copy.pixels.foreach_get(buffer)
        flipped = buffer.reshape(-1, 4).copy()
        flipped[:, 1] = np.float32(1.0) - flipped[:, 1]
        adapter._write_pixels(copy, flipped, probe, "PNG")
    finally:
        bpy.data.images.remove(copy)
    probed, depth, _color_type = read_png(probe)
    writer_keeps_16bit = depth == 16 and probed == [(r, 65535 - g, b, a) for r, g, b, a in WORDS16]
    print(f"DirectX 16-bit PNG: Blender's writer {'keeps' if writer_keeps_16bit else 'does not keep'} the values in this build - "
          f"{'converted exactly' if writer_keeps_16bit else 'refused, naming the image and the format'}")
    bind(sixteen)
    if writer_keeps_16bit:
        table, entry, console = exported("Sixteen")
        check(table["map_geometry_normal"] == "textures/normal16_opengl.png", f"the library does not reference the converted 16-bit file: {table.get('map_geometry_normal')!r}")
        pixels, depth, _color_type = read_png(out / "textures" / "normal16_opengl.png")
        check(depth == 16 and pixels == [(r, 65535 - g, b, a) for r, g, b, a in WORDS16], f"the converted 16-bit file: {depth}-bit, {sum(p != q for p, q in zip(pixels, WORDS16))} pixels differ")
        check(len(conversion_lines(console)) == 1 and entry["textures"][0]["conversion"]["target"] == "textures/normal16_opengl.png", f"the conversion of the 16-bit file is not reported: {console}")
    else:
        try:
            export(out / "Sixteen.scene.toml")
            raise AssertionError("the export finished although Blender's writer does not keep the values of a 16-bit PNG")
        except RuntimeError as error:  # Blender hands an operator's ERROR report to the caller
            refused(str(error), "Sixteen", "'normal16.png'", "16-bit PNG", "DirectX", "reading that file back gives other values", "OpenGL")
        check(not (out / "Sixteen.scene.toml").exists() and not (out / "Sixteen.scene.materials.toml").exists()
              and not (out / "textures" / "normal16_opengl.png").exists(), "a lossy converted file or a scene was written")
        report = json.loads((out / "Sixteen.scene.materials.report.json").read_text(encoding="utf-8"))
        check([(e["name"], e["status"]) for e in report["materials"]] == [("Sixteen", "refused")] and "textures" not in report["materials"][0]
              and report["library"] is None and "16-bit PNG" in report["materials"][0]["refused"][0], f"the report of the refused 16-bit map: {report['materials']}")
        # The control: the same 16-bit file in the OpenGL convention is copied as it is - the file is fine, the writer is not exact.
        sixteen_gl, _node = normal_material("SixteenOpenGL", "normal16.png", "OPENGL")
        bind(sixteen_gl)
        table, entry, console = exported("SixteenOpenGL")
        check((out / "textures" / "normal16.png").read_bytes() == (source / "normal16.png").read_bytes() and "conversion" not in entry["textures"][0]
              and not conversion_lines(console), f"an OpenGL 16-bit normal map was not copied as it is: {console}")

    # (d) A 32-bit float EXR and a half-float EXR: red, blue and alpha the same numbers, green 1 - g within
    #     the precision of the written file (measured: exact, Blender writes both as 32-bit float).
    float32_material, _node = normal_material("Float32", "normal32.exr", "DIRECTX")
    half_material, _node = normal_material("Half", "normal16f.exr", "DIRECTX")
    for name, filename, known, material in (("Float32", "normal32.exr", FLOAT32, float32_material), ("Half", "normal16f.exr", HALF, half_material)):
        node_name = next(n.name for n in material.node_tree.nodes if n.bl_idname == "ShaderNodeNormalMap")
        bind(material)
        table, entry, console = exported(name)
        check(table["map_geometry_normal"] == f"textures/{Path(filename).stem}_opengl.exr", f"the library does not reference the converted EXR: {table.get('map_geometry_normal')!r}")
        pixels, types, compression = read_exr(out / "textures" / f"{Path(filename).stem}_opengl.exr")
        print(f"DirectX {name} EXR: written as {'half' if types['A'] == 1 else '32-bit float'} channels, compression {compression}")
        step = 0.0 if types["A"] == 2 else 2.0 ** -11  # a half file holds the nearest half
        want = np.array([(r, np.float32(1.0) - np.float32(g), b, a) for r, g, b, a in known], dtype=np.float32)
        got = np.array(pixels, dtype=np.float32)
        check(len(got) == WIDTH * HEIGHT and np.array_equal(got[:, [0, 2, 3]], want[:, [0, 2, 3]]), f"{name}: red, blue or alpha differ in the converted EXR")
        error = float(np.max(np.abs(got[:, 1] - want[:, 1])))
        check(error <= step, f"{name}: green is not 1 - G0 within {step}: max error {error}")
        check(len(conversion_lines(console)) == 1 and entry["textures"][0]["conversion"] == {
            "source": (source / filename).as_posix(), "target": f"textures/{Path(filename).stem}_opengl.exr",
            "reason": f"the Normal Map node {node_name!r} reads the image in the DirectX convention, with the green channel pointing down; "
                      "Aether reads a normal map in the OpenGL convention, so the green channel was flipped (g' = 1 - g) and red, blue and alpha kept"},
              f"the conversion of {name} is not reported: {console} {entry['textures']}")

    # A flipped file of the target's name with other pixels is refused, not overwritten.
    bind(float32_material)
    (out / "textures" / "normal32_opengl.exr").write_bytes((source / "normal32.exr").read_bytes())  # the DirectX file itself: not the flip
    try:
        export(out / "collision.scene.toml")
        raise AssertionError("the export overwrote a file that does not hold the conversion")
    except RuntimeError as error:
        refused(str(error), "Float32", "normal32_opengl.exr", "does not hold", "not overwritten")
    check((out / "textures" / "normal32_opengl.exr").read_bytes() == (source / "normal32.exr").read_bytes(), "the file was overwritten")
    print(f"DirectX normal maps: the green channel flipped exactly into <stem>_opengl.<ext> for an 8-bit PNG, a 32-bit float EXR and a half-float EXR; "
          f"16-bit PNG {'converted' if writer_keeps_16bit else 'refused'}; OpenGL copies byte-identical")

print(f"blender_to_aether OpenPBR materials through the exporter: {CHECKS} checks passed in total")
if FAILURES:
    print(f"blender_to_aether OpenPBR materials: {len(FAILURES)} FAILED checks ({'fail-before mode' if FAIL_BEFORE else 'unexpected'}):")
    for failure in FAILURES:
        print(f"  {failure}")
    raise SystemExit(1)
