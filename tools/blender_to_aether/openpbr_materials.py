"""Blender's OpenPBR Surface node and Aether's OpenPBR materials, both through the OpenPBR identifiers.

Blender 5.4 and newer ship the OpenPBR Surface node (`ShaderNodeBsdfOpenPBR`, rendered by Cycles and
EEVEE). Its sockets ARE the OpenPBR inputs: a socket's identifier is the OpenPBR name in Title Case
(`socket_key`), its class says what a length is measured in - a `NodeSocketFloatDistance` is a scene
length, the thin film a `NodeSocketFloatWavelengthUm` - and its defaults are the specification's
defaults. So neither direction needs a per-socket table, and no value is scaled by hand: the
parameters are validated with `scene_to_aether.openpbr`, and an OpenPBR length changes its unit only
through `scene_to_aether.openpbr.convert_length`.

    Blender -> Aether   `export_material()`       one material as the exporter takes it: the parameter
                                                   table of its OpenPBR node, and what else there is
                                                   to say about it (warnings, ignored outputs, maps)
                          `material_parameters()`  the parameter table alone (raises on a refusal)
    Aether -> Blender   `build_node()`            the node and its textures for a parameter table
                                                   (used by tools that render an Aether material)

What is exact, and therefore exported as a texture reference:

* an unlinked socket: its value (a length converted from scene units into OpenPBR's);
* `geometry_opacity` <- the Alpha output of an image; a colour input <- its Color output;
* `geometry_normal` / `geometry_coat_normal` <- the Color output through a tangent-space Normal Map
  node of strength 1 that names no UV layer. In the OpenGL convention the image file is copied as it
  is; in the DirectX convention (`convention = 'DIRECTX'`, the green channel pointing down) the
  exporter flips the green channel into a new file (`g' = 1 - g`, red, blue and alpha unchanged):
  Aether reads a normal map in the OpenGL convention. The flip is exact or nothing: the written
  file is read back and compared with the source at the precision of the data (`_flipped_file`);
* a float input <- the Red output of a Separate Color node fed by an image;
* `emission_luminance` <- that Red output directly, or through one Multiply node whose other
  input is a constant: the map times the material's scale (the one math shape that is exact);
* `specular_roughness` <- Green and `base_metalness` <- Blue of ONE image: the packed `map_orm`;
* how an Image Texture node samples its image, as the map's sampling metadata (Aether README, Texture
  metadata; `engine_space_transform`, `_texture_sampling`): the node's own texture transform and the
  Mapping nodes before it, folded into one `<map>_uv_scale` / `_uv_rotation` / `_uv_translation`
  triple; `extension` as `<map>_wrap_u` and `_wrap_v`; `interpolation` Linear or Closest as
  `<map>_filter`; the vector from `Texture Coordinate.UV` (or a UV Map node naming the UV layer the
  exported OBJ carries) as the `uv` projection; `projection` Box, Sphere or Tube with the vector from
  `Texture Coordinate.Object` as `<map>_projection = box` / `sphere` / `tube`. Aether's projections
  ARE Blender's (the Cycles kernel of build c90c5498ec8d, `svm_node_tex_image_mapping` and
  `svm_node_tex_image_box`, EEVEE's `gpu_shader_material_tex_image.bsl.hh`): the box picks one
  axis plane by the object-space normal at the default `projection_blend` of 0, sphere and tube take
  the direction from the object-space point (0.5, 0.5, 0.5) after Blender's `texco_remap_square`; the
  engine evaluates them in the object space of the instance, in its Y-up axes (Blender `(x, y, z)` is
  Aether `(x, z, -y)`, the conversion the mesh export makes), with the V flip every image lookup goes
  through (`engine_space_transform`). The exporter converts nothing; a Blender CPU render of a unit
  cube under each projection is the oracle the engine's shader function is tested against.

What is exported as an approximation and said so, in the report (`approximations`) and on the console:

* `interpolation` Cubic or Smart as `<map>_filter = linear`: Aether has a bilinear or a nearest
  filter and no cubic one.

What is refused, never approximated, with a ConversionError that names the node:

* anything else a material does to an OpenPBR input. In particular Blender takes the luminance of a
  colour that is plugged straight into a float socket (measured on 5.4.0 Alpha 2c94f41737bf:
  0.2126 / 0.7152 / 0.0722), while an Aether float map reads the red channel, so that connection is
  not the same map. A texture uses the active render UV layer of the mesh; a node graph that selects
  other coordinates (another output of Texture Coordinate, a named UV map the export does not carry,
  a vertex colour, a Normal Map node on a named UV layer) has no Aether equivalent;
* a normal map in the DirectX convention when there is no texture directory to write the flipped
  file to (textures referenced in place), or when Blender's image writer does not write that file
  back exactly - a 16-bit PNG in Blender 5.4.0 Alpha (`_flipped_file`);
* a texture transform that is not a scale-rotation-translation triple about the view axis: a Mapping
  node that is not of type Point or takes its Location, Rotation or Scale from the graph, a rotation
  about X or Y, a non-uniform scale that follows a rotation (`compose_transforms`); a transform
  together with a box, sphere or tube projection (Blender transforms the vector before it projects
  it, Aether the projected coordinates); the parts of an Image Texture node's own texture mapping
  Aether has no key for: its vector type, projection and axes, and its clamp; a `projection_blend`
  other than 0 (0 is Blender's default, the hard switch between the planes; a blend mixes the three
  planes' colors, which is not a texture-coordinate lookup and has no Aether key); `color_mapping`;
  the layer or pass it reads from a multilayer image;
* a data map (every map but those of the colour inputs) whose image is in a colour space: Aether
  reads such a map as raw numbers (`data`), so the image has to be Non-Color in Blender;
* a map of a length input, unless one scene unit is that input's OpenPBR unit: Blender measures the
  socket in scene units and cannot convert a texture;
* a tangent. Blender's `Geometry Tangent` is a vector per shading point, Aether's `map_geometry_tangent`
  a direction in the plane of the texture coordinates; the two are not the same thing (a known
  limitation, there is no conversion).

What is exported as Aether renders it and reported in a warning: Blender material settings that are
not OpenPBR inputs and that Aether has no equivalent for - blended or clipped alpha, backface
culling, a displacement method, a thickness model - and a linked Volume, Displacement or Thickness
output of the material output. DITHERED opacity and no culling, the defaults, match Aether.

One deviation of Blender's node from the specification is preserved, not corrected: its
`subsurface_radius` default of 1 is one scene unit (a metre in a metric scene) where OpenPBR's 1 is
one centimetre. The export converts the physical length, so the exported material is what Blender
renders.
"""
from __future__ import annotations

import math
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import bpy
import numpy as np

from scene_to_aether.format import ConversionError
from scene_to_aether.openpbr import (
    CENTIMETRE, COLOR3, DATA, DESCRIPTION, FLOAT, INPUTS, MICROMETRE, SRGB, TAGS, TEXTURABLE, TEXTURE_PROJECTIONS, VECTOR3,
    convert_length, default_colorspace, input_of_map, length_from_metres, texture_metadata_of, validate_parameters,
)

SURFACE_NODE = "ShaderNodeBsdfOpenPBR"
NORMAL_INPUTS = frozenset({"geometry_normal", "geometry_coat_normal"})
# The conventions a Normal Map node can be in. OpenGL: the green channel points up, which is how Aether
# and Harmonia read a normal map. DirectX: the green channel points down; the exporter flips it.
OPENGL, DIRECTX = "OPENGL", "DIRECTX"
# Blender's file formats a float buffer is written in as it is; a byte buffer is always written as a PNG.
FLOAT_FILE_FORMATS = frozenset({"OPEN_EXR", "PNG", "TIFF", "HDR"})
CONVERTED_SUFFIX = "_opengl"  # <stem>_opengl.<ext>: the OpenGL-convention copy of a DirectX normal map
# Aether's tangent maps store a direction in the plane of the texture coordinates; Blender's node
# takes a tangent per shading point. There is no conversion between the two.
TANGENT_INPUTS = frozenset({"geometry_tangent", "geometry_coat_tangent"})
REROUTE_NODE = "NodeReroute"
# Material Output inputs that hold a graph of their own; Aether has a surface graph only.
OUTPUT_GRAPHS = {"Volume": "volume", "Displacement": "displacement", "Thickness": "thickness"}

# ---- capability probe: a texture attached to the socket itself ---------------------------------
# Blender 5.4.0 Alpha (c90c5498ec8d) has no factor sub-sockets: `NodeSocketFloatFactor` is the class of the
# float inputs and has only the generic socket RNA, `NodeSocketColorFactor` does not exist (colour inputs are
# `NodeSocketColor`), and no class of the node's sockets exposes a texture property. A texture reaches an
# OpenPBR input through the node graph only. A build that gives a socket one of these properties is detected
# here; the exporter does not read such a socket yet, and says so per socket instead of ignoring it.
FACTOR_SOCKET_CLASSES = ("NodeSocketColorFactor", "NodeSocketFloatFactor")
SOCKET_TEXTURE_PROPERTIES = (
    "texture", "texture_scale", "texture_rotation", "texture_translation", "texture_mapping", "uv_map",
    "interpolation", "extension", "projection",
)

# Blender socket classes that carry a length, and what each one measures.
DISTANCE_SOCKET = "NodeSocketFloatDistance"  # a scene length: scene units, each scale_length metres
WAVELENGTH_UM_SOCKET = "NodeSocketFloatWavelengthUm"  # micrometres, which are OpenPBR's unit too

# Blender colour spaces (OCIO names) as ColorInterop interop IDs.
COLORSPACES = {
    "sRGB": SRGB,
    "Non-Color": DATA,
    "Linear Rec.709": "lin_rec709_scene",
    "Linear Rec.2020": "lin_rec2020_scene",
    "ACEScg": "lin_ap1_scene",
}
_BLENDER_NAME_OF = {token: name for name, token in COLORSPACES.items()}

# The Image Texture node as a new node is in Blender 5.4.0 Alpha (c90c5498ec8d): flat, repeating, linear, the first layer
# of the file. What a map's node sets beyond that is either exported - its sampling metadata, below - or refused.
# The image user's frame settings (frame, offset, cyclic) select a frame of a sequence or a movie, which are refused as
# sources, and a still image is loaded by its literal file name whatever they say (measured: a FILE image whose path
# holds `####` does not resolve a frame): they are neither exported nor refused.
TEXTURE_PROJECTION = "FLAT"
TEXTURE_EXTENSION = "REPEAT"
TEXTURE_INTERPOLATION = "Linear"
TEXTURE_MAPPING_TYPE = "POINT"
TEXTURE_MAPPING = "FLAT"
TEXTURE_MAPPING_AXES = ("X", "Y", "Z")
TEXTURE_COLOR_BLEND = "MIX"

# ---- sampling metadata (Aether README, Texture metadata) --------------------------------------
# `<map>_wrap_u` / `_wrap_v`: Blender's one `extension` for both axes. This build has no per-axis variant
# (measured on c90c5498ec8d: the node's RNA has `extension` alone), so both keys carry the same token.
WRAP_MODES = {"REPEAT": "repeat", "EXTEND": "clamp", "CLIP": "border", "MIRROR": "mirror"}
# `<map>_filter`: Linear and Closest are Aether's two filters; Cubic and Smart have no counterpart.
FILTERS = {"Linear": "linear", "Closest": "nearest"}
CUBIC_FILTERS = ("Cubic", "Smart")
# `<map>_projection`: Flat is the `uv` projection, the default (no key). The others are Blender's own
# projections, which Aether evaluates as Cycles does (the module docstring): exported exactly.
PROJECTIONS = {"BOX": "box", "SPHERE": "sphere", "TUBE": "tube"}
PROJECTION_VECTORS = {"FLAT": "UV", "BOX": "Object", "SPHERE": "Object", "TUBE": "Object"}
BLENDER_PROJECTIONS = {token: projection for projection, token in PROJECTIONS.items()}
TEX_COORD_NODE = "ShaderNodeTexCoord"
UV_MAP_NODE = "ShaderNodeUVMap"
MAPPING_NODE = "ShaderNodeMapping"


def socket_key(socket) -> str:
    """The OpenPBR identifier of an OpenPBR node socket: its Title Case name in lower case."""

    return socket.identifier.lower().replace(" ", "_")


def socket_name(key: str) -> str:
    """The inverse of `socket_key`: the identifier Blender gives the socket of an OpenPBR input."""

    return " ".join("IOR" if part == "ior" else part.capitalize() for part in key.split("_"))


LENGTH_UNITS = (CENTIMETRE, MICROMETRE)


def openpbr_length(key: str, value: float, socket, scale_length: float) -> float:
    """A Blender value of the input `key` in OpenPBR's unit. The socket class says what Blender
    measures with; an OpenPBR length arriving through another class is an error, never a guess."""

    unit = INPUTS[key].unit
    if unit not in LENGTH_UNITS:
        return float(value)
    if unit == CENTIMETRE and socket.bl_idname == DISTANCE_SOCKET:
        # scene units -> metres (one unit is scale_length metres) -> OpenPBR's centimetres
        return length_from_metres(key, float(value) * scale_length)
    if unit == MICROMETRE and socket.bl_idname == WAVELENGTH_UM_SOCKET:
        return float(value)  # Blender measures the thin film in OpenPBR's unit
    raise ConversionError(f"{key} is an OpenPBR length in {unit}, but Blender measures it with a {socket.bl_idname}")


def blender_length(key: str, value: float, socket, scale_length: float) -> float:
    """The inverse of `openpbr_length`: an OpenPBR value in the unit Blender's `socket` measures with
    (scene units for a distance socket, micrometres for the thin film)."""

    unit = INPUTS[key].unit
    if unit not in LENGTH_UNITS:
        return float(value)
    if unit == CENTIMETRE and socket.bl_idname == DISTANCE_SOCKET:
        return convert_length(key, value, "m") / scale_length
    if unit == MICROMETRE and socket.bl_idname == WAVELENGTH_UM_SOCKET:
        return float(value)  # Blender measures the thin film in OpenPBR's unit
    raise ConversionError(f"{key} is an OpenPBR length in {unit}, but Blender measures it with a {socket.bl_idname}")


def length_map_is_exact(key: str, scale_length: float) -> bool:
    """Whether a texture of the length input `key` means the same in Blender and in Aether: Blender measures
    the socket in scene units and a texture is not converted, Aether reads the map in OpenPBR's unit, so the
    two agree only when one scene unit is that unit (a centimetre scene for a distance socket). The unit scale
    is a float32 in Blender (0.01 is held as 0.0099999997...), so the comparison allows for that rounding."""

    unit = INPUTS[key].unit
    return math.isclose(scale_length, {"cm": 0.01, "um": 1.0e-6}[unit], rel_tol=1.0e-6, abs_tol=0.0)


def scene_scale_length(scene) -> float:
    """Metres per Blender unit of `scene` (`unit_settings.scale_length`; 1.0 for a metric scene)."""

    scale = float(scene.unit_settings.scale_length)
    if not math.isfinite(scale) or scale <= 0.0:
        raise ConversionError(f"the unit scale of the scene is {scale!r}, not a positive length")
    return scale


def factor_socket_classes() -> tuple[str, ...]:
    """The factor socket classes this Blender defines (`bpy.types`): `NodeSocketFloatFactor` alone in 5.4.0
    Alpha (c90c5498ec8d)."""

    return tuple(name for name in FACTOR_SOCKET_CLASSES if hasattr(bpy.types, name))


def socket_texture_properties(socket) -> tuple[str, ...]:
    """The texture properties the class of `socket` exposes: none in Blender 5.4.0 Alpha (c90c5498ec8d), where a
    texture reaches an OpenPBR input through the node graph only. A build that attaches one to the socket itself
    (a factor sub-socket) is seen here, and the export reports the socket, so it is not ignored."""

    properties = socket.bl_rna.properties
    return tuple(name for name in SOCKET_TEXTURE_PROPERTIES if name in properties)


def _surface_link(material):
    """The active material output of `material` and the link that feeds its Surface input, followed through
    reroutes; (None, None) when there is no such output or nothing feeds the surface."""

    tree = material.node_tree
    if tree is None:
        return None, None
    output = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial" and n.is_active_output), None)
    if output is None:
        return None, None
    links = output.inputs["Surface"].links
    if not links:
        return output, None
    link = links[0]
    seen: set[str] = set()
    while link.from_node.bl_idname == REROUTE_NODE and link.from_node.name not in seen:
        seen.add(link.from_node.name)
        inner = link.from_node.inputs[0].links
        if not inner:
            break
        link = inner[0]
    return output, link


def surface_node(material):
    """The OpenPBR Surface node whose BSDF feeds the material's active output - through reroutes - or None."""

    _output, link = _surface_link(material)
    if link is None or link.from_node.bl_idname != SURFACE_NODE or link.from_socket.name != "BSDF":
        return None
    return link.from_node


@dataclass(frozen=True)
class _Source:
    """An image as a material graph reaches it, with the node the messages name: the Image Texture
    node, or - when `flip_green` is set - the Normal Map node that reads the image in the DirectX
    convention (the green channel pointing down): the exported file then has its green channel flipped.
    `metadata` is the sampling metadata of the Image Texture node as `<map>_<key>` keys without the map
    (`engine_space_transform`, `_texture_sampling`), `approximations` what of it is not exact."""

    image: object
    node: object
    flip_green: bool = False
    metadata: dict[str, object] = field(default_factory=dict)
    approximations: tuple[str, ...] = ()


@dataclass(frozen=True)
class TextureExport:
    """One map as it is written.

    `conversion` is set when the written file is not the image's own: the OpenGL-convention copy of a
    DirectX normal map, as `{"source", "target", "reason"}`. `metadata` holds the sampling keys the map
    carries beyond the defaults (Aether README, Texture metadata), `approximations` the sentences that
    say which of them are not exact."""

    map: str  # the Aether key
    image: str  # the Blender image's name
    source: str  # the image's file, or `packed` / `generated`
    path: str  # the path written to the library
    colorspace: str  # the map's colour space token
    conversion: dict[str, str] | None = None
    metadata: dict[str, object] = field(default_factory=dict)
    approximations: list[str] = field(default_factory=list)


EXPORTED, REFUSED, SKIPPED = "exported", "refused", "skipped-non-openpbr"


@dataclass
class MaterialExport:
    """One material as the exporter takes it.

    `status` is `exported` (the parameter table is in `params`), `refused` (the graph has no exact Aether
    equivalent; `refused` says why, nothing is exported) or `skipped-non-openpbr` (the surface is another shader
    or nothing feeds it). `warnings` names what Blender set and Aether has no equivalent for, `notices` what
    the export did to a texture that the user should know (a DirectX normal map it converted), `approximations`
    what the export wrote although it is not exact (a cubic filter as linear), `ignored_outputs` the Material Output inputs that hold a graph Aether does not export, `textures` the maps
    written. A material's custom properties `description` and `tags` are read like an object's: both are
    written to the material table and listed here.
    """

    status: str
    node: str = ""
    node_type: str = ""
    params: dict[str, object] | None = None
    textures: list[TextureExport] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    approximations: list[str] = field(default_factory=list)
    ignored_outputs: list[str] = field(default_factory=list)
    description: str = ""
    tags: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)


# ---- the texture transform -----------------------------------------------------------------------
# A texture transform in Blender's UV space as Blender's Mapping node (type Point) and an Image Texture node's own
# texture mapping define it (Cycles `svm_mapping` and `TextureMapping::compute_transform`, EEVEE `mapping_point` and
# the matrix of `BKE_texture_mapping_init`, all read from Blender's main branch, the build's branch; Blender 5.4
# has no CPU path that evaluates a shader node, so this is a reading of the source, not a measurement):
#     p' = translation + Rot(rotation) * (scale * p),   Rot(t) = [[cos t, -sin t], [sin t, cos t]],
# the scale per axis first, then the rotation about the view axis (counter-clockwise in UV space), then the
# translation - the formula of Aether's `<map>_uv_*` keys. Aether evaluates the transform on the texture
# coordinates of the OBJ, which the exporter writes with the V flipped (`v' = 1 - v`, `flip_uv_v`), and samples
# the first image row at `v' = 0` where Blender samples it at `v = 1`: the same texel is `q' = (q.x, 1 - q.y)`.


@dataclass(frozen=True)
class UvTransform:
    """`p' = translation + Rot(rotation) * (scale * p)` on a texture coordinate (u, v): the rotation in radians,
    counter-clockwise about the view axis."""

    scale: tuple[float, float]
    rotation: float
    translation: tuple[float, float]

    def is_identity(self) -> bool:
        return self.scale == (1.0, 1.0) and self.rotation == 0.0 and self.translation == (0.0, 0.0)


IDENTITY_TRANSFORM = UvTransform((1.0, 1.0), 0.0, (0.0, 0.0))


def compose_transforms(first: UvTransform, second: UvTransform, what: str) -> UvTransform:
    """The transform that applies `first`, then `second` - Blender applies a Mapping node before the Image
    Texture node's own texture mapping, and Mapping nodes in the order they are wired - when that is a
    scale-rotation-translation triple: `second` scales uniformly, or `first` does not rotate. A non-uniform
    scale after a rotation shears the coordinates, which the triple cannot hold: refused, naming `what`."""

    uniform = second.scale[0] == second.scale[1]
    if not uniform and first.rotation != 0.0:
        raise ConversionError(
            f"{what}: a rotation of {math.degrees(first.rotation):g} degrees followed by the non-uniform scale "
            f"({second.scale[0]:g}, {second.scale[1]:g}): the two together are not a scale-rotation-translation "
            "triple, the only transform Aether's uv_scale, uv_rotation and uv_translation keys hold"
        )
    cos, sin = math.cos(second.rotation), math.sin(second.rotation)
    sx, sy = second.scale
    return UvTransform(
        scale=(sx * first.scale[0], sy * first.scale[1]),
        rotation=first.rotation + second.rotation if uniform else second.rotation,
        translation=(
            second.translation[0] + cos * sx * first.translation[0] - sin * sy * first.translation[1],
            second.translation[1] + sin * sx * first.translation[0] + cos * sy * first.translation[1],
        ),
    )


def engine_space_transform(transform: UvTransform, flip_v: bool = True) -> UvTransform:
    """The same lookup in the texture coordinates of the exported OBJ.

    With `flip_v` (the operator's default) the OBJ carries `F(p) = (p.x, 1 - p.y)` and the engine samples
    the first image row at `v = 0`, so the lookup that lands on the texel Blender looks up with `q` is
    `F(q)`: the Blender transform conjugated by the flip, `F o T o F`. With scale (sx, sy), the rotation t
    and the translation (tx, ty) that is the scale (sx, sy), the rotation -t and the translation
    `(tx - sy * sin t, 1 - ty - sy * cos t)` (the flip mirrors the v axis, which reverses the rotation and
    moves the origin). Without the flip the engine's texture coordinates are Blender's and the transform is
    unchanged. The conversion is its own inverse, and the test script proves it point for point against
    `mathutils` as Blender's rotation and scale."""

    if not flip_v:
        return transform
    sx, sy = transform.scale
    theta = transform.rotation
    tx, ty = transform.translation
    cos, sin = math.cos(theta), math.sin(theta)
    return UvTransform((sx, sy), -theta, (tx - sy * sin, 1.0 - ty - sy * cos))


def _upstream(socket):
    return socket.links[0].from_socket if socket.links else None


def _require_upstream(socket, what: str):
    upstream = _upstream(socket)
    if upstream is None:
        raise ConversionError(f"{what} is not connected to an image")
    return upstream


def _unexported_texture_settings(node) -> list[str]:
    """What an Image Texture node sets that Aether has no key for, as `setting = value`; empty when nothing of
    the kind is set. The transform, the wrap mode, the filter and the projection are exported instead
    (`_texture_sampling`). The image user's frame settings (frame, offset, cyclic, auto-refresh) are neither:
    they select a frame of a sequence or a movie, which are refused as sources, and a still image is loaded by
    its literal file name whatever they say (measured on 5.4.0 Alpha: a `FILE` image whose path holds `####`
    does not resolve a frame)."""

    found: list[str] = []
    mapping = node.texture_mapping
    if mapping.vector_type != TEXTURE_MAPPING_TYPE:
        found.append(f"texture_mapping.vector_type = {mapping.vector_type!r}")
    if mapping.mapping != TEXTURE_MAPPING:
        found.append(f"texture_mapping.mapping = {mapping.mapping!r}")
    if (mapping.mapping_x, mapping.mapping_y, mapping.mapping_z) != TEXTURE_MAPPING_AXES:
        found.append(f"texture_mapping.mapping = {(mapping.mapping_x, mapping.mapping_y, mapping.mapping_z)}")
    if mapping.use_min or mapping.use_max:
        found.append(f"texture_mapping.use_min/use_max = {(mapping.use_min, mapping.use_max)}")
    color = node.color_mapping
    if color.use_color_ramp:
        found.append("color_mapping.use_color_ramp = True")
    if (color.brightness, color.contrast, color.saturation) != (1.0, 1.0, 1.0):
        found.append(f"color_mapping.brightness/contrast/saturation = {(color.brightness, color.contrast, color.saturation)}")
    if color.blend_type != TEXTURE_COLOR_BLEND or color.blend_factor != 0.0:
        found.append(f"color_mapping.blend_type = {color.blend_type!r}, color_mapping.blend_factor = {color.blend_factor}")
    user = node.image_user
    if user.layer_name:
        found.append(f"image_user.layer_name = {user.layer_name!r}")
    if user.pass_name:
        found.append(f"image_user.pass_name = {user.pass_name!r}")
    return found


def _own_transform(node) -> UvTransform:
    """The Image Texture node's own texture transform - `texture_mapping`: translation, rotation, scale - as a
    `UvTransform`. Blender applies it after the Mapping nodes before the node (Cycles `TextureMapping::compile_begin`,
    EEVEE `node_shader_gpu_tex_mapping`, both before the projection). The parts Aether has no key for are
    refused by `_unexported_texture_settings`; a rotation about X or Y, which would turn the z of the vector
    into the lookup, is refused here."""

    mapping = node.texture_mapping
    translation = tuple(float(value) for value in mapping.translation)
    rotation = tuple(float(value) for value in mapping.rotation)
    scale = tuple(float(value) for value in mapping.scale)
    if not all(math.isfinite(value) for value in translation + rotation + scale):
        raise ConversionError(
            f"the Image Texture node {node.name!r} of image {node.image.name!r} has a texture mapping with a non-finite "
            f"translation {translation}, rotation {rotation} or scale {scale}"
        )
    if rotation[0] != 0.0 or rotation[1] != 0.0:
        raise ConversionError(
            f"the Image Texture node {node.name!r} of image {node.image.name!r} rotates its texture mapping by "
            f"({rotation[0]:g}, {rotation[1]:g}, {rotation[2]:g}) radians: Aether rotates the texture coordinates about "
            "the view axis alone"
        )
    return UvTransform((scale[0], scale[1]), rotation[2], (translation[0], translation[1]))


def _mapping_node_transform(node) -> UvTransform:
    """A Mapping node before an Image Texture node as a `UvTransform`: of type Point, with constant Location,
    Rotation and Scale; a muted node passes its vector through and is the identity. Anything else has no Aether
    equivalent and is refused, naming the node and the setting."""

    if node.mute:
        return IDENTITY_TRANSFORM
    if node.vector_type != TEXTURE_MAPPING_TYPE:
        raise ConversionError(
            f"the Mapping node {node.name!r} is of type {node.vector_type!r}: Aether's uv_scale, uv_rotation and "
            "uv_translation keys hold a point transform (type Point)"
        )
    values = {}
    for name in ("Location", "Rotation", "Scale"):
        socket = node.inputs[name]
        if socket.is_linked:
            raise ConversionError(
                f"the Mapping node {node.name!r} takes its {name} from the node graph ({socket.links[0].from_node.name!r}): "
                "a transform that is not constant has no Aether equivalent"
            )
        values[name] = tuple(float(value) for value in socket.default_value)
    for name, value in values.items():
        if not all(math.isfinite(component) for component in value):
            raise ConversionError(f"the Mapping node {node.name!r} has a non-finite {name} {value}")
    rx, ry, rz = values["Rotation"]
    if rx != 0.0 or ry != 0.0:
        raise ConversionError(
            f"the Mapping node {node.name!r} rotates by ({rx:g}, {ry:g}, {rz:g}) radians: Aether rotates the texture "
            "coordinates about the view axis alone"
        )
    return UvTransform((values["Scale"][0], values["Scale"][1]), rz, (values["Location"][0], values["Location"][1]))


def _vector_chain(image_node) -> tuple[list, object]:
    """The Mapping nodes before an Image Texture node's Vector input, the one nearest the image first, and the
    socket that feeds the first of them (None when nothing does); reroutes are followed. The walk stops at the
    first node that is neither a Mapping node nor a reroute."""

    stages: list = []
    socket = image_node.inputs["Vector"]
    seen: set[str] = set()
    while socket.is_linked:
        link = socket.links[0]
        node = link.from_node
        if node.name in seen:
            break
        seen.add(node.name)
        if node.bl_idname == REROUTE_NODE:
            socket = node.inputs[0]
            continue
        if node.bl_idname != MAPPING_NODE:
            return stages, link.from_socket
        stages.append(node)
        socket = node.inputs["Vector"]
    return stages, None


def _check_vector_source(socket, projection, uv_layers, stages) -> None:
    """Whether the socket that feeds the Mapping nodes (or the image node itself) is the coordinate system of the
    node's projection: `Texture Coordinate.UV`, or a UV Map node naming the UV layer the export carries, for Flat;
    `Texture Coordinate.Object` for Box, Sphere and Tube. `uv_layers` is the set of active render UV layer names of
    the meshes that use the material (None when they are not known). Anything else is refused, naming the node."""

    where = f"the Mapping node {stages[-1].name!r}" if stages else "the Image Texture node"
    if socket is None:
        if projection != TEXTURE_PROJECTION:
            raise ConversionError(
                f"nothing feeds the Vector input of {where} while projection = {projection!r}: Blender projects the "
                f"texture coordinates of the mesh, not the object space Aether's {PROJECTIONS[projection]} projection "
                "reads; connect the Object output of a Texture Coordinate node"
            )
        return
    node = socket.node
    wanted = PROJECTION_VECTORS[projection]
    if node.bl_idname == TEX_COORD_NODE:
        if socket.name != wanted:
            raise ConversionError(
                f"{where} takes its vector from the {socket.name!r} output of the Texture Coordinate node {node.name!r}: "
                f"the {projection.lower()} projection reads its {wanted} output, and {socket.name!r} is another coordinate "
                "system Aether has no projection for"
            )
        if node.object is not None:
            raise ConversionError(
                f"the Texture Coordinate node {node.name!r} takes its object coordinates from the object {node.object.name!r}: "
                "Aether's projections read the object space of the instance itself"
            )
        if node.from_instancer:
            raise ConversionError(
                f"the Texture Coordinate node {node.name!r} reads the coordinates of the parent of the instance "
                "(from_instancer): Aether's projections read the object space of the instance itself"
            )
        return
    if node.bl_idname == UV_MAP_NODE:
        if projection != TEXTURE_PROJECTION:
            raise ConversionError(
                f"{where} takes its vector from the UV Map node {node.name!r}: the {projection.lower()} projection reads "
                "the object space (the Object output of a Texture Coordinate node)"
            )
        if node.from_instancer:
            raise ConversionError(
                f"the UV Map node {node.name!r} reads the UV layer of the parent of the instance (from_instancer), "
                "not the layer the exported OBJ carries"
            )
        if node.uv_map and (uv_layers is None or not set(uv_layers) <= {node.uv_map}):
            if uv_layers is None:
                carried = "not known to this export"
            else:
                carried = ", ".join(repr(name) for name in sorted(uv_layers)) or "no UV layer"
            raise ConversionError(
                f"the UV Map node {node.name!r} names the UV layer {node.uv_map!r}. The exported OBJ carries the active "
                f"render UV layer of each mesh (here: {carried}); Aether samples every map with the coordinates of the "
                "OBJ, so the map is the same only when that layer is the one the node names. Leave the node's UV map "
                "empty, or make that layer the active render layer of every mesh that uses the material"
            )
        return
    raise ConversionError(
        f"{node.bl_idname} {node.name!r} feeds the Vector input of {where}: Aether has no projection for a vector a node "
        "computes. A texture takes the texture coordinates of the mesh (Texture Coordinate.UV, or a UV Map node naming "
        "the UV layer the export carries) or, for a box, sphere or tube projection, the object space (Texture Coordinate.Object)"
    )


def _texture_sampling(node, uv_layers, flip_v: bool) -> tuple[dict[str, object], list[str]]:
    """How an Image Texture node samples its image: the `<map>_<key>` sampling metadata of Aether that differs from
    the defaults (Aether README, Texture metadata), as key -> value without the map, and the approximations among
    them, one sentence each.

    The projection comes from the node's `projection` and the coordinate system that feeds it - Box, Sphere and
    Tube from `Texture Coordinate.Object` are exported exactly, Aether evaluates them as Cycles does; the transform is the
    chain of Mapping nodes before the node folded with the node's own texture mapping (`compose_transforms`), then
    converted into the texture coordinates of the exported OBJ (`engine_space_transform`); `extension` is the wrap
    mode of both axes and `interpolation` the filter. Refused, naming the node: a setting Aether has no key for, a
    vector from another coordinate system, a transform that is not a triple about the view axis, a transform
    together with a projection other than Flat, and a `projection_blend` other than Blender's default of 0."""

    settings = _unexported_texture_settings(node)
    if settings:
        raise ConversionError(
            f"the Image Texture node {node.name!r} of image {node.image.name!r} sets {', '.join(settings)}: Aether has "
            "no key for any of them"
        )
    projection = node.projection
    if projection != TEXTURE_PROJECTION and projection not in PROJECTIONS:
        raise ConversionError(
            f"the Image Texture node {node.name!r} of image {node.image.name!r} projects with {projection!r}: Aether's "
            "projections are uv, box, sphere and tube, and this one has no equivalent"
        )
    if node.extension not in WRAP_MODES:
        raise ConversionError(
            f"the Image Texture node {node.name!r} of image {node.image.name!r} extends with {node.extension!r}: Aether's "
            "wrap modes are repeat, clamp, border and mirror, and this one has no equivalent"
        )
    if projection != TEXTURE_PROJECTION and node.projection_blend != 0.0:
        raise ConversionError(
            f"the Image Texture node {node.name!r} of image {node.image.name!r} sets projection_blend = "
            f"{node.projection_blend:g}: Aether's box projection is Blender's at the default blend of 0, the hard switch "
            "between the planes; a blend mixes the colors of the three planes, which is not a texture-coordinate lookup "
            "and has no Aether key"
        )
    stages, source = _vector_chain(node)
    if stages and source is None:
        raise ConversionError(
            f"nothing feeds the Vector input of the Mapping node {stages[-1].name!r}: Blender transforms the constant "
            "(0, 0, 0), not the texture coordinates of the mesh; connect the UV output of a Texture Coordinate node"
        )
    _check_vector_source(source, projection, uv_layers, stages)
    transform = IDENTITY_TRANSFORM
    for mapping in reversed(stages):  # the node nearest the coordinates is applied first
        transform = compose_transforms(transform, _mapping_node_transform(mapping), f"the Mapping node {mapping.name!r}")
    transform = compose_transforms(transform, _own_transform(node), f"the Image Texture node {node.name!r}")
    if projection != TEXTURE_PROJECTION and not transform.is_identity():
        raise ConversionError(
            f"the Image Texture node {node.name!r} of image {node.image.name!r} projects with {projection!r} and transforms "
            "its vector (a Mapping node before it, or its own texture mapping): Blender transforms the vector before it "
            "projects it and Aether transforms the projected coordinates, so the two agree only for the Flat projection"
        )
    engine = engine_space_transform(transform, flip_v)
    metadata: dict[str, object] = {}
    if engine.scale != (1.0, 1.0):
        metadata["uv_scale"] = [engine.scale[0], engine.scale[1]]
    if engine.rotation != 0.0:
        metadata["uv_rotation"] = math.degrees(engine.rotation)
    if engine.translation != (0.0, 0.0):
        metadata["uv_translation"] = [engine.translation[0], engine.translation[1]]
    wrap = WRAP_MODES[node.extension]
    if wrap != "repeat":
        metadata["wrap_u"] = wrap
        metadata["wrap_v"] = wrap
    interpolation = node.interpolation
    approximations: list[str] = []
    if interpolation in FILTERS:
        if interpolation != TEXTURE_INTERPOLATION:
            metadata["filter"] = FILTERS[interpolation]
    elif interpolation in CUBIC_FILTERS:
        metadata["filter"] = "linear"
        approximations.append(
            f"the Image Texture node {node.name!r} of image {node.image.name!r} interpolates with {interpolation!r}: "
            "Aether filters linearly or takes the nearest texel and has no cubic filter; the map is exported with "
            "filter = 'linear', an approximation (a cubic or a smart filter is softer than a bilinear one)"
        )
    else:
        raise ConversionError(
            f"the Image Texture node {node.name!r} of image {node.image.name!r} interpolates with {interpolation!r}: "
            "Aether's filters are linear and nearest, and this one has no equivalent"
        )
    if projection != TEXTURE_PROJECTION:
        metadata["projection"] = PROJECTIONS[projection]  # exact: Aether's projections are Blender's
    return metadata, approximations


def _image_source(node, uv_layers, flip_v: bool) -> _Source:
    """The image an Image Texture node holds, with how it samples it (`_texture_sampling`): the texture coordinates
    of the mesh through the Mapping nodes before it and its own texture mapping, as far as that is one transform
    about the view axis; its projection, wrap mode and filter."""

    if node.bl_idname != "ShaderNodeTexImage":
        raise ConversionError(f"{node.bl_idname} has no OpenPBR equivalent: an input can only take an image")
    if node.image is None:
        raise ConversionError("an Image Texture node without an image feeds an OpenPBR input")
    metadata, approximations = _texture_sampling(node, uv_layers, flip_v)
    return _Source(node.image, node, metadata=metadata, approximations=tuple(approximations))


def _colorspace(image) -> str:
    name = image.colorspace_settings.name
    if name not in COLORSPACES:
        raise ConversionError(f"image {image.name!r} uses the colour space {name!r}, which has no ColorInterop id")
    return COLORSPACES[name]


def map_is_data(map_key: str) -> bool:
    """Whether Aether reads a map as raw numbers (`data`): every map the shared table declares `data` by default
    (`default_colorspace`), and the packed `map_orm`, which is no OpenPBR input and is data too."""

    name = input_of_map(map_key)
    return name not in INPUTS or default_colorspace(name) == DATA


def _write_copy(image, target: Path) -> None:
    """Write an image that exists only inside the .blend file (packed or generated) to `target`.

    The buffer is saved as it is; no view transform touches it. The original image is not modified.
    """

    copy = image.copy()
    try:
        copy.filepath_raw = str(target)
        copy.file_format = image.file_format or "PNG"
        copy.save()
    finally:
        bpy.data.images.remove(copy)
    if not target.is_file():
        raise ConversionError(f"image {image.name!r} could not be written to {target}")


def _converted_format(image) -> str:
    """The file format Blender writes the OpenGL-convention copy of `image` in: the image's own format
    when that keeps a float buffer (an EXR as EXR, a 16-bit PNG as a 16-bit PNG), else PNG - a byte
    image is its decoded bytes whatever its file is, and a PNG keeps them."""

    if image.is_float and image.file_format in FLOAT_FILE_FORMATS:
        return image.file_format
    return "PNG"


CONVERTED_EXTENSIONS = {"OPEN_EXR": ".exr", "PNG": ".png", "TIFF": ".tiff", "HDR": ".hdr"}


def _decoded(path: Path, width: int, height: int, colorspace: str):
    """The pixels of the image file `path` as Blender decodes it - `width * height` rows of R, G, B, A
    float32, the form `image.pixels` gives - or None when Blender cannot read it as that size."""

    try:
        image = bpy.data.images.load(str(path))
    except RuntimeError:
        return None
    try:
        if (int(image.size[0]), int(image.size[1])) != (width, height):
            return None
        # The same colour space setting as the source, so both are decoded alike.
        image.colorspace_settings.name = colorspace
        pixels = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
    finally:
        bpy.data.images.remove(image)
    return pixels.reshape(-1, 4)


def _flipped_exactly(original, written) -> bool:
    """Whether `written` is `original` with its green channel flipped, exactly: red, blue and alpha the
    same numbers, and green the same at the precision of the data. Both are `width * height` rows of
    R, G, B, A float32 as Blender decodes them. An 8- or 16-bit image holds steps of 1/255 or 1/65535
    (the comparison is made on the steps), a half-float image the nearest half, a float image the float."""

    if original.shape != written.shape:
        return False
    if not bool((original[:, (0, 2, 3)] == written[:, (0, 2, 3)]).all()):
        return False
    green = original[:, 1]
    for scale in (255.0, 65535.0):
        steps = np.rint(green * scale)
        if bool((np.abs(green * scale - steps) < 1.0e-3).all()):
            return bool((np.rint(written[:, 1] * scale) == scale - steps).all())
    flipped = np.float32(1.0) - green
    if bool((written[:, 1] == flipped).all()):
        return True

    def as_half(values):
        return values.astype(np.float16).astype(np.float32)

    # A half-float source: the flip is written back as the nearest half, which is all such a file holds.
    return bool((as_half(green) == green).all() and (written[:, 1] == as_half(flipped)).all())


def _pixel_depth(image, pixels) -> str:
    """The precision of an image's pixels for messages: `8-bit` for a byte image; for a float buffer
    `16-bit` when every value is a step of 1/65535 (a 16-bit PNG or TIFF), `16-bit float` when every
    value is a half, else `32-bit float`."""

    if not image.is_float:
        return "8-bit"
    if bool(((pixels >= 0.0) & (pixels <= 1.0)).all()) and bool((np.abs(pixels * 65535.0 - np.rint(pixels * 65535.0)) < 1.0e-3).all()):
        return "16-bit"
    if bool((pixels.astype(np.float16).astype(np.float32) == pixels).all()):
        return "16-bit float"
    return "32-bit float"


def _write_pixels(copy, pixels, target: Path, file_format: str) -> None:
    """Write `pixels` (float32 `width * height * 4`, the form `image.pixels` takes) with the image
    `copy` - whose buffer was read once (`_flipped_file`), because an image copy has none until its
    pixels are read - to `target`, through Blender's image writer, in `file_format`. Raises when
    Blender cannot write it. Nothing here is exact by reputation: `_flipped_file` reads the file back."""

    copy.pixels.foreach_set(pixels.reshape(-1))
    copy.update()
    copy.filepath_raw = str(target)
    copy.file_format = file_format
    copy.save()


def _flipped_file(image, normal_node, target: Path, path: str, label: str) -> dict[str, str]:
    """Write `image` with its green channel flipped to `target` (`g' = 1 - g`; red, blue and alpha
    unchanged) and return the record of the conversion for the report; `path` is the name the library
    references, `label` starts the refusals.

    The flip goes through Blender's image writer (`_write_pixels`) and is exact or nothing: the
    written file is read back and compared with the source (`_flipped_exactly`); when it differs, the
    file is removed and the conversion refused with a message that names the image and its format.
    Nothing is approximated.

    Measured on Blender 5.4.0 Alpha (c90c5498ec8d): an 8-bit PNG and a 32-bit float EXR are written
    back exactly; a half-float EXR is written as a 32-bit float EXR, which keeps every value; a 16-bit
    PNG is not written back exactly - its float buffer gets other values even when the image is only
    loaded and saved - so a 16-bit PNG is refused in that build. A file of the target's name that
    already holds this conversion is reused; one with other pixels is refused, not overwritten."""

    width, height = int(image.size[0]), int(image.size[1])
    if width == 0 or height == 0:
        raise ConversionError(f"{label}: the image {image.name!r} has no pixels")
    copy = image.copy()
    try:
        original = np.empty(width * height * 4, dtype=np.float32)
        # Reading the copy's pixels also gives the copy its buffer: an image copy has none until its
        # pixels are read, and a copy without a buffer cannot be saved.
        copy.pixels.foreach_get(original)
        original = original.reshape(-1, 4)
        flipped = original.copy()
        flipped[:, 1] = np.float32(1.0) - original[:, 1]
        written = _decoded(target, width, height, image.colorspace_settings.name)
        if written is not None and _flipped_exactly(original, written):
            return _conversion_record(image, normal_node, path)
        if target.exists():
            raise ConversionError(
                f"{label}: {target} exists and does not hold the image {image.name!r} with its green channel "
                "flipped, so it was not overwritten"
            )
        file_format = _converted_format(image)
        try:
            _write_pixels(copy, flipped, target, file_format)
        except (RuntimeError, OSError) as error:
            target.unlink(missing_ok=True)
            raise ConversionError(f"{label}: Blender could not write the image {image.name!r} flipped to {target}: {error}") from error
        written = _decoded(target, width, height, image.colorspace_settings.name)
        if written is None or not _flipped_exactly(original, written):
            target.unlink(missing_ok=True)
            raise ConversionError(
                f"{label}: the DirectX normal map {image.name!r} ({_pixel_depth(image, original)} {file_format}) was not "
                f"converted: Blender wrote the flipped image to {target.name}, but reading that file back gives other "
                "values than the source with its green channel flipped (red, blue and alpha have to be the same), so the "
                f"file was removed rather than exported lossy. Flip the green channel with an image tool and set the "
                f"Normal Map node {normal_node.name!r} to OpenGL"
            )
    finally:
        bpy.data.images.remove(copy)
    return _conversion_record(image, normal_node, path)


def _conversion_record(image, normal_node, path: str) -> dict[str, str]:
    return {
        "source": _image_origin(image),
        "target": path,
        "reason": f"the Normal Map node {normal_node.name!r} reads the image in the DirectX convention, with the green "
                  "channel pointing down; Aether reads a normal map in the OpenGL convention, so the green channel was "
                  "flipped (g' = 1 - g) and red, blue and alpha kept",
    }


def _texture_file(source: _Source, texture_dir: Path | None, copy_textures: bool, map_key: str, where: str) -> tuple[str, dict[str, str] | None]:
    """The path of a map as it is written, and the record of a conversion when the file is not the
    image's own (else None): a copy under `texture_dir` (relative to the library), or the image's own
    file. A normal map the Normal Map node reads in the DirectX convention is written as the
    OpenGL-convention copy `<stem>_opengl.<ext>` with its green channel flipped (`_flipped_file`)."""

    image = source.image
    if image.source == "TILED":
        raise ConversionError(f"image {image.name!r} is a UDIM tile set, which one Aether material cannot bind")
    if image.source in {"SEQUENCE", "MOVIE"}:
        raise ConversionError(f"image {image.name!r} is a {image.source.lower()}, which a static texture cannot be")
    on_disk = image.source == "FILE" and image.packed_file is None
    if texture_dir is None or not copy_textures:
        if source.flip_green:
            raise ConversionError(
                f"{where}: {map_key}: the Normal Map node {source.node.name!r} reads the image {image.name!r} in the "
                "DirectX convention, with the green channel pointing down, where Aether reads a normal map in the OpenGL "
                "convention. The green channel can only be flipped into a new file, which this export does not write: "
                "it references textures where they are. Export with copied textures, or set the node to OpenGL with an "
                "image in that convention"
            )
        if not on_disk:
            raise ConversionError(f"image {image.name!r} exists only inside the .blend file: export copies textures")
        path = Path(bpy.path.abspath(image.filepath, library=image.library))
        if not path.is_file():
            raise ConversionError(f"image {image.name!r}: the file {path} does not exist")
        return path.as_posix(), None
    texture_dir.mkdir(parents=True, exist_ok=True)
    if source.flip_green:
        file_format = _converted_format(image)
        stem = Path(bpy.path.abspath(image.filepath, library=image.library)).stem if on_disk else Path(image.name).stem
        target = texture_dir / f"{stem}{CONVERTED_SUFFIX}{CONVERTED_EXTENSIONS[file_format]}"
        path = f"{texture_dir.name}/{target.name}"
        return path, _flipped_file(image, source.node, target, path, f"{where}: {map_key}")
    if on_disk:
        original = Path(bpy.path.abspath(image.filepath, library=image.library))
        if not original.is_file():
            raise ConversionError(f"image {image.name!r}: the file {original} does not exist")
        target = texture_dir / original.name
        if target.exists():
            if target.read_bytes() != original.read_bytes():
                raise ConversionError(f"two different images are called {target.name!r}: {original} and {target}")
        else:
            shutil.copyfile(original, target)
    else:
        extension = (image.file_format or "PNG").lower()
        target = texture_dir / f"{Path(image.name).stem}.{extension}"
        if not target.exists():
            _write_copy(image, target)
    return f"{texture_dir.name}/{target.name}", None


def _image_origin(image) -> str:
    """Where the export took an image from: its file, or `packed` / `generated` (inside the .blend file)."""

    if image.packed_file is not None:
        return "packed"
    if image.source != "FILE":
        return image.source.lower()
    return bpy.path.abspath(image.filepath, library=image.library).replace("\\", "/")


def _tangent_refusal(key: str, node) -> str:
    socket = "Geometry Coat Tangent" if key == "geometry_coat_tangent" else "Geometry Tangent"
    return (
        f"{key}: {node.bl_idname} feeds the {socket} socket. Blender reads it as a tangent per shading point, a vector "
        f"at each point of the surface; Aether's map_{key} is a tangent map, a direction in the plane of the texture "
        "coordinates read from an image through the UV set. The two are not the same thing and there is no conversion, "
        "so a tangent is not exported (a known limitation, tools/README.md)"
    )


def _resolve(socket, key: str, maps: dict, channels: dict, scale_length: float, uv_layers, flip_v: bool) -> None:
    """Classify what feeds the OpenPBR input `key`: a map in `maps`, or one image channel in
    `channels` (decided afterwards, when the packed roughness/metalness pair is known)."""

    kind = INPUTS[key].kind
    if key not in TEXTURABLE:
        raise ConversionError(f"{key}: Aether binds no texture to this input; unlink it and set a value")
    upstream = _upstream(socket)
    node = upstream.node
    if key in TANGENT_INPUTS:
        raise ConversionError(_tangent_refusal(key, node))
    if INPUTS[key].unit in LENGTH_UNITS and not length_map_is_exact(key, scale_length):
        raise ConversionError(
            f"{key}: a texture of a length. Blender measures the socket in scene units and does not convert a texture, "
            f"Aether reads map_{key} in {INPUTS[key].unit}; the two agree only when one scene unit is one "
            f"{INPUTS[key].unit} (the scene's unit scale is {scale_length:g} m)"
        )
    scale = 1.0
    if node.bl_idname == "ShaderNodeMath" and key == "emission_luminance" and node.operation == "MULTIPLY":
        # The map times the material's scale. Aether keeps the two apart (`emission_luminance` and
        # `map_emission_luminance`; the renderers multiply them), so this one shape is exact.
        fed = [candidate for candidate in node.inputs[:2] if candidate.links]  # a Math node has a third, unused input
        free = [candidate for candidate in node.inputs[:2] if not candidate.links]
        if len(fed) == 1 and len(free) == 1:
            scale = float(free[0].default_value)
            upstream = fed[0].links[0].from_socket
            node = upstream.node
    if node.bl_idname == "ShaderNodeTexImage":
        source = _image_source(node, uv_layers, flip_v)
        if (upstream.name == "Alpha" and key == "geometry_opacity") or (upstream.name == "Color" and kind == COLOR3):
            maps[f"map_{key}"] = source
        elif upstream.name == "Color" and kind == FLOAT:
            raise ConversionError(
                f"{key}: the Colour of an image feeds it directly. Blender takes the luminance of a colour "
                "at a float socket and an Aether map reads the red channel, so this is not the same texture. "
                "Insert a Separate Color node and connect its Red output to export the red channel")
        else:
            raise ConversionError(f"{key}: the {upstream.name} output of an image does not feed a {kind} input")
        return
    if node.bl_idname == "ShaderNodeSeparateColor":
        if kind != FLOAT:
            raise ConversionError(f"{key} takes {kind}, not the single channel a Separate Color node outputs")
        if node.mode != "RGB":
            raise ConversionError(f"{key}: a Separate Color node in {node.mode} mode separates no colour channels")
        source = _image_source(_require_upstream(node.inputs["Color"], f"the Separate Color node feeding {key}").node, uv_layers, flip_v)
        channels[key] = (source, upstream.name, scale)
        return
    if node.bl_idname == "ShaderNodeNormalMap" and key in NORMAL_INPUTS:
        if node.space != "TANGENT":
            raise ConversionError(f"{key}: a Normal Map node in {node.space} space has no OpenPBR equivalent")
        if node.uv_map:
            raise ConversionError(
                f"{key}: the Normal Map node {node.name!r} reads the UV layer {node.uv_map!r}. Aether samples every map "
                "with the mesh's single UV set, so the map is not the same")
        convention = getattr(node, "convention", OPENGL)  # a file from before the property exists is OpenGL
        if convention not in (OPENGL, DIRECTX):
            raise ConversionError(f"{key}: the Normal Map node {node.name!r} is in the {convention!r} convention, neither OpenGL nor DirectX")
        if not math.isclose(node.inputs["Strength"].default_value, 1.0, rel_tol=0.0, abs_tol=1.0e-6):
            raise ConversionError(f"{key}: a Normal Map node with a strength other than 1 has no OpenPBR equivalent")
        # `base` (ORIGINAL / DISPLACED, the latter the default) picks the normal the map is applied to when a
        # Displacement graph has moved it; without one the displaced normal is the original, and with one the
        # export already reports that Aether has no displacement. Both positions are accepted.
        # The OpenGL convention is Aether's; the DirectX convention (green pointing down) is exported through a
        # copy of the image with its green channel flipped (`_flipped_file`).
        source = _image_source(_require_upstream(node.inputs["Color"], f"the Normal Map node feeding {key}").node, uv_layers, flip_v)
        maps[f"map_{key}"] = _Source(source.image, node, convention == DIRECTX, source.metadata, source.approximations)
        return
    raise ConversionError(f"{key} is driven by {node.bl_idname}, which has no OpenPBR equivalent")


def _float_maps(channels: dict, maps: dict) -> None:
    """Turn the image channels feeding float inputs into maps. An Aether map reads the red channel;
    the one exception is the packed `map_orm`: specular_roughness from Green and base_metalness from
    Blue of the same image."""

    roughness = channels.get("specular_roughness")
    metalness = channels.get("base_metalness")
    packed = (roughness is not None and metalness is not None and roughness[0].image is metalness[0].image
              and roughness[1] == "Green" and metalness[1] == "Blue")
    if packed:
        if (roughness[0].metadata, roughness[0].approximations) != (metalness[0].metadata, metalness[0].approximations):
            raise ConversionError(
                "specular_roughness and base_metalness read one image through two Image Texture nodes that sample it "
                "differently (a transform, a wrap mode, a filter or a projection): the packed map_orm is written from one "
                "node, so both nodes have to sample the image alike"
            )
        maps["map_orm"] = roughness[0]
    for key, (source, channel, _scale) in channels.items():
        if packed and key in ("specular_roughness", "base_metalness"):
            continue
        if channel != "Red":
            raise ConversionError(
                f"{key}: fed from the {channel} output of an image. An Aether map reads the red channel; only "
                "specular_roughness <- Green together with base_metalness <- Blue of one image is the packed map_orm")
        maps[f"map_{key}"] = source


def _material_description_and_tags(material) -> tuple[str, list[str]]:
    """The material's custom properties `description` (a string) and `tags` (a comma-separated string or a
    list), read as the exporter reads an object's."""

    raw = material.get("description")
    description = raw.strip() if isinstance(raw, str) else ""
    raw_tags = material.get("tags")
    if not raw_tags:
        return description, []
    if isinstance(raw_tags, str):
        return description, [tag.strip() for tag in raw_tags.split(",") if tag.strip()]
    return description, [str(tag) for tag in raw_tags]


def _material_state_warnings(material, where: str, ignored_outputs: list[str]) -> list[str]:
    """Blender material settings that are no OpenPBR input and that Aether cannot represent, each as a warning
    that names the material and the setting. DITHERED opacity (the default) is Aether's stochastic
    `geometry_opacity`; no culling is Aether shading both sides; `BUMP` is the normal map Aether exports - these
    pass silently."""

    warnings: list[str] = []
    if material.surface_render_method == "BLENDED":
        warnings.append(
            f"{where}: surface_render_method = 'BLENDED' blends the surface over what is behind it. Aether resolves "
            "geometry_opacity stochastically, as Blender does when DITHERED, and exports the surface that way"
        )
    blend_method = getattr(material, "blend_method", None)  # deprecated in 5.4: it follows surface_render_method there
    if blend_method == "CLIP":
        warnings.append(
            f"{where}: blend_method = 'CLIP' with alpha_threshold = {material.alpha_threshold:g} keeps a pixel only above "
            "the threshold. Aether resolves opacity stochastically and has no threshold"
        )
    if material.use_backface_culling:
        warnings.append(
            f"{where}: use_backface_culling = True hides the back side of the faces. Aether shades both sides, so the "
            "surface is exported double-sided"
        )
    if material.use_backface_culling_shadow:
        warnings.append(
            f"{where}: use_backface_culling_shadow = True hides the back side of the faces from shadow rays. Aether's "
            "shadow rays see both sides"
        )
    if "Displacement" in ignored_outputs and material.displacement_method != "BUMP":
        warnings.append(
            f"{where}: displacement_method = {material.displacement_method!r} moves the surface with the displacement "
            "graph. Aether has no displacement: the surface is exported undisplaced"
        )
    if material.use_thickness_from_shadow:
        warnings.append(
            f"{where}: use_thickness_from_shadow = True (thickness_mode = {material.thickness_mode!r}) models the thickness "
            "of the object for its refraction. Aether has no thickness model: transmission is transmission_color, "
            "transmission_depth and transmission_scatter"
        )
    if material.refraction_depth != 0.0:
        warnings.append(
            f"{where}: refraction_depth = {material.refraction_depth:g} approximates the object's thickness for two "
            "refraction events. Aether has no refraction depth: transmission_depth is the OpenPBR input"
        )
    return warnings


def export_material(
    material,
    scene,
    texture_dir: Path | None = None,
    *,
    copy_textures: bool = True,
    uv_layers=None,
    flip_uv_v: bool = True,
) -> MaterialExport:
    """One material as the exporter takes it.

    Every available input of the OpenPBR node is written out explicitly, in OpenPBR's units. Textures are
    copied under `texture_dir` (their paths are relative to the library beside it) or, with
    `copy_textures=False`, referenced where they are. `scene` supplies the unit scale. A graph without an
    exact Aether equivalent is `REFUSED` with the message that names the node; what is written although it
    is not exact - a cubic filter as linear - is listed in `approximations`.
    A normal map the Normal Map node reads in the DirectX convention is copied with its green channel
    flipped into `<stem>_opengl.<ext>` (`TextureExport.conversion`, and a line in `notices`); a copy that
    Blender does not write back exactly is refused with the message that names the image and its format.

    How an Image Texture node samples its image is the map's sampling metadata (`_texture_sampling`). The
    texture transform is written for the OBJ the exporter writes: with `flip_uv_v` (the operator's default)
    its V is flipped, and the transform is converted into those coordinates (`engine_space_transform`).
    `uv_layers` is the set of active render UV layer names of the meshes that use the material - the layer the
    OBJ carries - so a UV Map node naming it is accepted (None, the default, when the meshes are not known:
    then only a node that names no layer is).
    """

    output, link = _surface_link(material)
    if link is None or link.from_node.bl_idname != SURFACE_NODE or link.from_socket.name != "BSDF":
        return MaterialExport(
            SKIPPED, node=link.from_node.name if link else "", node_type=link.from_node.bl_idname if link else ""
        )
    node = link.from_node
    where = f"material {material.name!r}"
    result = MaterialExport(EXPORTED, node.name, node.bl_idname)
    result.ignored_outputs = [name for name in OUTPUT_GRAPHS if output.inputs[name].links]
    result.warnings = [
        f"{where}: the {name} output of the material output is linked. Aether has no {OUTPUT_GRAPHS[name]} graph, it is "
        "not exported" + (" and a normal map is applied to the undisplaced normal" if name == "Displacement" else "")
        for name in result.ignored_outputs
    ]
    result.warnings += _material_state_warnings(material, where, result.ignored_outputs)
    result.description, result.tags = _material_description_and_tags(material)
    for socket in node.inputs:
        exposing = socket_texture_properties(socket)
        if exposing:
            result.warnings.append(
                f"{where}: the socket {socket.identifier!r} of this Blender carries {', '.join(exposing)}. A texture "
                "attached to the socket itself is not read yet; only the node graph is exported"
            )
    try:
        result.params, result.textures, result.notices, result.approximations = _parameters(
            node, scene, texture_dir, copy_textures, where, uv_layers, flip_uv_v
        )
    except ConversionError as error:
        result.status = REFUSED
        result.params = None
        result.textures = []
        result.notices = []
        result.approximations = []
        result.refused = [str(error)]
    return result


def _parameters(node, scene, texture_dir: Path | None, copy_textures: bool, where: str, uv_layers, flip_v: bool):
    """The Aether parameter table of the OpenPBR `node`, the maps it wrote, the notices and the approximations."""

    scale_length = scene_scale_length(scene)
    params: dict[str, object] = {}
    maps: dict[str, _Source] = {}
    channels: dict[str, tuple[_Source, str, float]] = {}  # the image, its output, the Multiply constant
    for socket in node.inputs:
        if socket.is_unavailable:
            continue
        key = socket_key(socket)
        if key not in INPUTS:
            # A socket Blender adds to the node that OpenPBR does not define: nothing may feed it.
            if socket.links:
                raise ConversionError(f"{where}: the Blender socket {socket.identifier!r} is not an OpenPBR input")
            continue
        if socket.links:
            _resolve(socket, key, maps, channels, scale_length, uv_layers, flip_v)
            continue
        kind = INPUTS[key].kind
        if kind == FLOAT:
            params[key] = openpbr_length(key, socket.default_value, socket, scale_length)
        elif kind in (COLOR3, VECTOR3):
            value = [float(v) for v in socket.default_value[:3]]
            if kind == VECTOR3 and value == [0.0, 0.0, 0.0]:
                continue  # the unperturbed normal / tangent of the geometry
            params[key] = value
        else:
            params[key] = bool(socket.default_value)
    _float_maps(channels, maps)
    # The colour spaces are checked before a file is copied, so a refused map leaves nothing behind.
    colorspaces = {map_key: _colorspace(source.image) for map_key, source in maps.items()}
    for map_key, colorspace in colorspaces.items():
        image = maps[map_key].image
        if map_is_data(map_key) and colorspace != DATA:
            raise ConversionError(
                f"{where}: {map_key} is a data map, which Aether reads as raw numbers, but the image {image.name!r} is in "
                f"the colour space {image.colorspace_settings.name!r}. Set the image's colour space to Non-Color, or "
                "Aether would decode the numbers as colours"
            )
    textures: list[TextureExport] = []
    notices: list[str] = []
    approximations: list[str] = []
    for map_key in sorted(maps):
        source = maps[map_key]
        path, conversion = _texture_file(source, texture_dir, copy_textures, map_key, where)
        params[map_key] = path
        params[f"{map_key}_colorspace"] = colorspaces[map_key]
        # The sampling metadata in the format's order, only what differs from the defaults.
        params.update({f"{map_key}_{key}": value for key, value in source.metadata.items()})
        textures.append(TextureExport(map_key, source.image.name, _image_origin(source.image), path, colorspaces[map_key], conversion, dict(source.metadata), list(source.approximations)))
        if conversion is not None:
            # One console line per converted image (the exporter prints the notices).
            notices.append(
                f"{where}: {map_key}: the image {source.image.name!r} is read in the DirectX convention by the Normal Map "
                f"node {source.node.name!r}; its green channel was flipped into {path}, the OpenGL convention Aether reads"
            )
        for sentence in source.approximations:
            # One console line per approximate map (the exporter prints the approximations).
            approximations.append(f"{where}: {map_key}: approximation: {sentence}")
    if "map_emission_luminance" in maps:
        # Aether: the luminance of a mapped emitter is the material's scale times the map. A linked
        # socket has no value of its own in Blender: the scale is the constant of the Multiply node
        # the input may pass through, or one.
        params["emission_luminance"] = channels["emission_luminance"][2]
    validate_parameters(params, where)
    return params, textures, notices, approximations


def material_parameters(
    material, scene, texture_dir: Path | None = None, *, copy_textures: bool = True, uv_layers=None, flip_uv_v: bool = True
) -> dict | None:
    """The Aether parameter table of `material`, or None when its surface is not an OpenPBR node.

    A graph without an exact Aether equivalent raises the refusal. The warnings and the approximations of the
    export (material settings Aether cannot represent, ignored outputs) come from `export_material`, which the
    exporter uses. `uv_layers` and `flip_uv_v` as in `export_material`.
    """

    result = export_material(material, scene, texture_dir, copy_textures=copy_textures, uv_layers=uv_layers, flip_uv_v=flip_uv_v)
    if result.status == SKIPPED:
        return None
    if result.status == REFUSED:
        raise ConversionError(result.refused[0])
    return dict(result.params)


BLENDER_WRAP = {token: blender for blender, token in WRAP_MODES.items()}
BLENDER_FILTER = {"linear": TEXTURE_INTERPOLATION, "nearest": "Closest"}


def _blender_sampling(map_key: str, params: Mapping[str, object]) -> tuple[str, str, UvTransform]:
    """How an Image Texture node in Blender samples the map `map_key` of an Aether table to show what Aether renders:
    its extension, its interpolation, its transform in Blender's UV space and its projection, from the map's
    `_wrap_u` / `_wrap_v`, `_filter`, `_uv_*` and `_projection` keys (the defaults where the table has none). The
    projections are Blender's own (the module docstring), so `box`, `sphere` and `tube` are shown as the node's
    projection of the object space; a projection together with a UV transform cannot be shown - Blender transforms
    the vector before it projects it, Aether the projected coordinates - and two wrap modes cannot either, Blender
    having one extension for both axes; both are refused, naming the key."""

    wrap_u = params.get(f"{map_key}_wrap_u", "repeat")
    wrap_v = params.get(f"{map_key}_wrap_v", "repeat")
    if wrap_u != wrap_v:
        raise ConversionError(
            f"{map_key}: wrap_u = {wrap_u!r} and wrap_v = {wrap_v!r}: Blender's Image Texture node has one extension for "
            "both axes, so the map cannot be shown with two wrap modes"
        )
    projection = params.get(f"{map_key}_projection", "uv")
    if projection not in TEXTURE_PROJECTIONS:
        raise ConversionError(f"{map_key}_projection = {projection!r} is not one of {', '.join(TEXTURE_PROJECTIONS)}")
    transform = UvTransform(
        tuple(float(value) for value in params.get(f"{map_key}_uv_scale", (1.0, 1.0))),
        math.radians(float(params.get(f"{map_key}_uv_rotation", 0.0))),
        tuple(float(value) for value in params.get(f"{map_key}_uv_translation", (0.0, 0.0))),
    )
    if projection != "uv" and not transform.is_identity():
        raise ConversionError(
            f"{map_key}_projection = {projection!r} with a uv_scale, uv_rotation or uv_translation: Blender transforms the "
            "vector before it projects it and Aether the projected coordinates, so the two agree only for the uv projection; "
            "the map cannot be shown as Aether samples it"
        )
    return BLENDER_WRAP[wrap_u], BLENDER_FILTER[params.get(f"{map_key}_filter", "linear")], engine_space_transform(transform), projection


def build_node(tree, params: Mapping[str, object], base_dir: Path, *, scale_length: float = 1.0, flip_v: bool = True):
    """Create an OpenPBR Surface node in `tree` from an Aether parameter table and return it.

    Textures load from `base_dir`; a map's colour space is its `_colorspace`, and its sampling metadata is shown:
    the wrap mode, the filter and the projection on the Image Texture node, the UV transform through a Mapping node
    in Blender's UV space (`_blender_sampling`, the inverse of the export's conversion). Aether numbers the rows
    of an image from `v = 0` and Blender from `v = 1`. With `flip_v` (the default) every `uv`-projected image is
    read through a Mapping node that flips V after the transform, which is right for a mesh imported from an
    Aether OBJ as it is. A mesh this add-on exported to Aether already carries the flipped V (`flip_uv_v`); for
    it pass `flip_v=False`. Such a graph is what `material_parameters` reads back. A `box`, `sphere` or `tube`
    projection is the node's own projection of `Texture Coordinate.Object` - Blender's projections, which Aether
    evaluates as Cycles does - and takes neither the V flip nor a transform (a transform with a projection is
    refused, `_blender_sampling`).
    """

    validate_parameters(params, "material")
    node = tree.nodes.new(SURFACE_NODE)
    coordinates = None  # the Texture Coordinate node, made when a vector is needed

    def mapping_node(transform: UvTransform):
        mapping = tree.nodes.new(MAPPING_NODE)
        mapping.vector_type = "POINT"
        mapping.inputs["Location"].default_value = (transform.translation[0], transform.translation[1], 0.0)
        mapping.inputs["Rotation"].default_value = (0.0, 0.0, transform.rotation)
        mapping.inputs["Scale"].default_value = (transform.scale[0], transform.scale[1], 1.0)
        return mapping

    def image_node(path: str, colorspace: str, map_key: str):
        nonlocal coordinates
        image = bpy.data.images.load(str(Path(base_dir) / path), check_existing=True)
        image.colorspace_settings.name = _BLENDER_NAME_OF[colorspace]
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.image = image
        extension, interpolation, transform, projection = _blender_sampling(map_key, params)
        texture.extension = extension
        texture.interpolation = interpolation
        vector = None  # the socket that feeds the image's Vector: None leaves the mesh's UV as it is
        if projection != "uv":
            # The node projects the object space itself, as the engine does; no transform and no V flip apply.
            texture.projection = BLENDER_PROJECTIONS[projection]
            if coordinates is None:
                coordinates = tree.nodes.new(TEX_COORD_NODE)
            tree.links.new(coordinates.outputs["Object"], texture.inputs["Vector"])
            return texture
        if not transform.is_identity() or flip_v:
            if coordinates is None:
                coordinates = tree.nodes.new(TEX_COORD_NODE)
            vector = coordinates.outputs["UV"]
        if not transform.is_identity():
            transform_node = mapping_node(transform)
            tree.links.new(vector, transform_node.inputs["Vector"])
            vector = transform_node.outputs["Vector"]
        if flip_v:
            flip = mapping_node(UvTransform((1.0, -1.0), 0.0, (0.0, 1.0)))
            tree.links.new(vector, flip.inputs["Vector"])
            vector = flip.outputs["Vector"]
        if vector is not None:
            tree.links.new(vector, texture.inputs["Vector"])
        return texture

    def channels_of(texture):
        separate = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(texture.outputs["Color"], separate.inputs["Color"])
        return separate

    for key, value in params.items():
        if key.endswith("_colorspace") or texture_metadata_of(key) is not None or key in (DESCRIPTION, TAGS):
            continue  # a map's metadata is read with the map (`image_node`); description and tags are not inputs
        if key.startswith("map_"):
            name = key[len("map_"):]
            if name in TANGENT_INPUTS:
                raise ConversionError(f"{key}: Blender's OpenPBR node has no texture-space tangent input; the map cannot be represented")
            if name in INPUTS and INPUTS[name].unit in LENGTH_UNITS and not length_map_is_exact(name, scale_length):
                raise ConversionError(
                    f"{key}: a map of a length, which Aether reads in {INPUTS[name].unit} and Blender's socket takes in "
                    f"scene units; the graph is exact only when one scene unit is one {INPUTS[name].unit} "
                    f"(scale_length is {scale_length:g} m)"
                )
            texture = image_node(str(value), str(params.get(f"{key}_colorspace", "data")), key)
            if name == "orm":
                separate = channels_of(texture)
                tree.links.new(separate.outputs["Green"], node.inputs[socket_name("specular_roughness")])
                tree.links.new(separate.outputs["Blue"], node.inputs[socket_name("base_metalness")])
            elif name == "geometry_opacity":
                tree.links.new(texture.outputs["Alpha"], node.inputs[socket_name(name)])
            elif INPUTS[name].kind == FLOAT:
                separate = channels_of(texture)
                if name == "emission_luminance":
                    scale = tree.nodes.new("ShaderNodeMath")
                    scale.operation = "MULTIPLY"
                    scale.inputs[1].default_value = float(params.get("emission_luminance", 1.0))
                    tree.links.new(separate.outputs["Red"], scale.inputs[0])
                    tree.links.new(scale.outputs[0], node.inputs[socket_name(name)])
                else:
                    tree.links.new(separate.outputs["Red"], node.inputs[socket_name(name)])
            elif name in NORMAL_INPUTS:
                normal = tree.nodes.new("ShaderNodeNormalMap")
                normal.space = "TANGENT"
                tree.links.new(texture.outputs["Color"], normal.inputs["Color"])
                tree.links.new(normal.outputs["Normal"], node.inputs[socket_name(name)])
            else:
                tree.links.new(texture.outputs["Color"], node.inputs[socket_name(name)])
            continue
        kind = INPUTS[key].kind
        socket = node.inputs[socket_name(key)]
        if kind == FLOAT:
            socket.default_value = blender_length(key, float(value), socket, scale_length)
        elif kind == COLOR3:
            socket.default_value = (*tuple(float(v) for v in value[:3]), 1.0)
        elif kind == VECTOR3:
            socket.default_value = tuple(float(v) for v in value[:3])
        else:
            socket.default_value = bool(value)
    return node
