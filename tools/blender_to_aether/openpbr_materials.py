"""Blender's OpenPBR Surface node and Aether's OpenPBR materials, both through the OpenPBR identifiers.

Blender 5.4 and newer ship the OpenPBR Surface node (`ShaderNodeBsdfOpenPBR`, rendered by Cycles and
EEVEE). Its sockets ARE the OpenPBR inputs: a socket's identifier is the OpenPBR name in Title Case
(`socket_key`), its class says what a length is measured in - a `NodeSocketFloatDistance` is a scene
length, the thin film a `NodeSocketFloatWavelengthUm` - and its defaults are the specification's
defaults. So neither direction needs a per-socket table, and no value is scaled by hand: the
parameters are validated with `scene_to_aether.openpbr`, and an OpenPBR length changes its unit only
through `scene_to_aether.openpbr.convert_length`.

    Blender -> Aether   `material_parameters()`   the OpenPBR node that feeds a material, as an
                                                  Aether parameter table (used by the exporter)
    Aether -> Blender   `build_node()`            the node and its textures for a parameter table
                                                  (used by tools that render an Aether material)

What is exact, and therefore exported as a texture reference:

* an unlinked socket: its value (a length converted from scene units into OpenPBR's);
* `geometry_opacity` <- the Alpha output of an image; a colour input <- its Color output;
* `geometry_normal` / `geometry_coat_normal` <- the Color output through a tangent-space Normal Map
  node of strength 1;
* a float input <- the Red output of a Separate Color node fed by an image;
* `emission_luminance` <- that Red output directly, or through one Multiply node whose other
  input is a constant: the map times the material's scale (the one math shape that is exact);
* `specular_roughness` <- Green and `base_metalness` <- Blue of ONE image: the packed `map_orm`.

Anything else a material does to an OpenPBR input is reported as a ConversionError that names the
node and is never approximated. In particular Blender takes the luminance of a colour that is plugged
straight into a float socket (measured on 5.4.0 Alpha 2c94f41737bf: 0.2126 / 0.7152 / 0.0722), while
an Aether float map reads the red channel, so that connection is not the same map. A texture uses the
active render UV layer of the mesh; a node graph that selects other coordinates has no Aether
equivalent.

One deviation of Blender's node from the specification is preserved, not corrected: its
`subsurface_radius` default of 1 is one scene unit (a metre in a metric scene) where OpenPBR's 1 is
one centimetre. The export converts the physical length, so the exported material is what Blender
renders.
"""
from __future__ import annotations

import math
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import bpy

from scene_to_aether.format import ConversionError
from scene_to_aether.openpbr import (
    CENTIMETRE, COLOR3, FLOAT, INPUTS, MICROMETRE, SRGB, TEXTURABLE, VECTOR3, convert_length, length_from_metres,
    validate_parameters,
)

SURFACE_NODE = "ShaderNodeBsdfOpenPBR"
NORMAL_INPUTS = frozenset({"geometry_normal", "geometry_coat_normal"})
# Aether's tangent maps store a direction in the plane of the texture coordinates; Blender's node
# has no input with that meaning, so these two maps cannot cross between the two.
TANGENT_INPUTS = frozenset({"geometry_tangent", "geometry_coat_tangent"})

# Blender socket classes that carry a length, and what each one measures.
DISTANCE_SOCKET = "NodeSocketFloatDistance"  # a scene length: scene units, each scale_length metres
WAVELENGTH_UM_SOCKET = "NodeSocketFloatWavelengthUm"  # micrometres, which are OpenPBR's unit too

# Blender colour spaces (OCIO names) as ColorInterop interop IDs.
COLORSPACES = {
    "sRGB": SRGB,
    "Non-Color": "data",
    "Linear Rec.709": "lin_rec709_scene",
    "Linear Rec.2020": "lin_rec2020_scene",
    "ACEScg": "lin_ap1_scene",
}
_BLENDER_NAME_OF = {token: name for name, token in COLORSPACES.items()}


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



def scene_scale_length(scene) -> float:
    """Metres per Blender unit of `scene` (`unit_settings.scale_length`; 1.0 for a metric scene)."""

    scale = float(scene.unit_settings.scale_length)
    if not math.isfinite(scale) or scale <= 0.0:
        raise ConversionError(f"the unit scale of the scene is {scale!r}, not a positive length")
    return scale


def surface_node(material):
    """The OpenPBR Surface node whose BSDF feeds the material's active output, or None."""

    tree = material.node_tree
    if tree is None:
        return None
    output = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial" and n.is_active_output), None)
    if output is None:
        return None
    links = output.inputs["Surface"].links
    if not links or links[0].from_node.bl_idname != SURFACE_NODE or links[0].from_socket.name != "BSDF":
        return None
    return links[0].from_node


@dataclass(frozen=True)
class _Source:
    """An image as a material graph reaches it, with the Image Texture node for messages."""

    image: object
    node: object


def _upstream(socket):
    return socket.links[0].from_socket if socket.links else None


def _require_upstream(socket, what: str):
    upstream = _upstream(socket)
    if upstream is None:
        raise ConversionError(f"{what} is not connected to an image")
    return upstream


def _image_source(node) -> _Source:
    """The image an Image Texture node holds, provided it samples the mesh's active render UV layer."""

    if node.bl_idname != "ShaderNodeTexImage":
        raise ConversionError(f"{node.bl_idname} has no OpenPBR equivalent: an input can only take an image")
    if node.image is None:
        raise ConversionError("an Image Texture node without an image feeds an OpenPBR input")
    vector = _upstream(node.inputs["Vector"])
    if vector is not None and not (vector.node.bl_idname == "ShaderNodeUVMap" and not vector.node.uv_map):
        raise ConversionError(f"{vector.node.bl_idname} selects the texture coordinates: a texture uses the active render UV layer")
    return _Source(node.image, node)


def _colorspace(image) -> str:
    name = image.colorspace_settings.name
    if name not in COLORSPACES:
        raise ConversionError(f"image {image.name!r} uses the colour space {name!r}, which has no ColorInterop id")
    return COLORSPACES[name]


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


def _texture_file(source: _Source, texture_dir: Path | None, copy_textures: bool) -> str:
    """The path of a map as it is written: a copy under `texture_dir` (relative to the library), or
    the image's own file."""

    image = source.image
    if image.source == "TILED":
        raise ConversionError(f"image {image.name!r} is a UDIM tile set, which one Aether material cannot bind")
    if image.source in {"SEQUENCE", "MOVIE"}:
        raise ConversionError(f"image {image.name!r} is a {image.source.lower()}, which a static texture cannot be")
    on_disk = image.source == "FILE" and image.packed_file is None
    if texture_dir is None or not copy_textures:
        if not on_disk:
            raise ConversionError(f"image {image.name!r} exists only inside the .blend file: export copies textures")
        path = Path(bpy.path.abspath(image.filepath, library=image.library))
        if not path.is_file():
            raise ConversionError(f"image {image.name!r}: the file {path} does not exist")
        return path.as_posix()
    texture_dir.mkdir(parents=True, exist_ok=True)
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
    return f"{texture_dir.name}/{target.name}"


def _resolve(socket, key: str, maps: dict, channels: dict) -> None:
    """Classify what feeds the OpenPBR input `key`: a map in `maps`, or one image channel in
    `channels` (decided afterwards, when the packed roughness/metalness pair is known)."""

    kind = INPUTS[key].kind
    if key not in TEXTURABLE:
        raise ConversionError(f"{key}: Aether binds no texture to this input; unlink it and set a value")
    upstream = _upstream(socket)
    node = upstream.node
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
        source = _image_source(node)
        if (upstream.name == "Alpha" and key == "geometry_opacity") or (upstream.name == "Color" and kind == COLOR3):
            maps[f"map_{key}"] = source
        elif upstream.name == "Color" and kind == VECTOR3:
            # Blender's tangent sockets take a direction per shading point; Aether's tangent maps
            # store a direction in the plane of the texture coordinates. Not the same texture.
            raise ConversionError(
                f"{key}: an image's Colour feeds a tangent socket. Blender reads it as a direction per "
                "shading point, an Aether tangent map as a direction in the plane of the texture "
                "coordinates, so this is not the same texture")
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
        source = _image_source(_require_upstream(node.inputs["Color"], f"the Separate Color node feeding {key}").node)
        channels[key] = (source, upstream.name, scale)
        return
    if node.bl_idname == "ShaderNodeNormalMap" and key in NORMAL_INPUTS:
        if node.space != "TANGENT":
            raise ConversionError(f"{key}: a Normal Map node in {node.space} space has no OpenPBR equivalent")
        if not math.isclose(node.inputs["Strength"].default_value, 1.0, rel_tol=0.0, abs_tol=1.0e-6):
            raise ConversionError(f"{key}: a Normal Map node with a strength other than 1 has no OpenPBR equivalent")
        maps[f"map_{key}"] = _image_source(_require_upstream(node.inputs["Color"], f"the Normal Map node feeding {key}").node)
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
        maps["map_orm"] = roughness[0]
    for key, (source, channel, _scale) in channels.items():
        if packed and key in ("specular_roughness", "base_metalness"):
            continue
        if channel != "Red":
            raise ConversionError(
                f"{key}: fed from the {channel} output of an image. An Aether map reads the red channel; only "
                "specular_roughness <- Green together with base_metalness <- Blue of one image is the packed map_orm")
        maps[f"map_{key}"] = source


def material_parameters(material, scene, texture_dir: Path | None = None, *, copy_textures: bool = True) -> dict | None:
    """The Aether parameter table of `material`, or None when its surface is not an OpenPBR node.

    Every available input of the node is written out explicitly, in OpenPBR's units. Textures are
    copied under `texture_dir` (their paths are relative to the library beside it) or, with
    `copy_textures=False`, referenced where they are. `scene` supplies the unit scale.
    """

    node = surface_node(material)
    if node is None:
        return None
    where = f"material {material.name!r}"
    scale_length = scene_scale_length(scene)
    params: dict[str, object] = {}
    maps: dict[str, _Source] = {}
    channels: dict[str, tuple[_Source, str]] = {}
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
            _resolve(socket, key, maps, channels)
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
    for map_key, source in maps.items():
        params[map_key] = _texture_file(source, texture_dir, copy_textures)
        params[f"{map_key}_colorspace"] = _colorspace(source.image)
    if "map_emission_luminance" in maps:
        # Aether: the luminance of a mapped emitter is the material's scale times the map. A linked
        # socket has no value of its own in Blender: the scale is the constant of the Multiply node
        # the input may pass through, or one.
        params["emission_luminance"] = channels["emission_luminance"][2]
    validate_parameters(params, where)
    return params


def build_node(tree, params: Mapping[str, object], base_dir: Path, *, scale_length: float = 1.0, flip_v: bool = True):
    """Create an OpenPBR Surface node in `tree` from an Aether parameter table and return it.

    Textures load from `base_dir`; a map's colour space is its `_colorspace`. Aether numbers the rows
    of an image from `v = 0` and Blender from `v = 1`. With `flip_v` (the default) every image is read
    through a Mapping node that flips V, which is right for a mesh imported from an Aether OBJ as it
    is. A mesh this add-on exported to Aether already carries the flipped V (`flip_uv_v`), and such a
    graph is what `material_parameters` reads back; for it pass `flip_v=False`, because a graph that
    selects other texture coordinates has no Aether equivalent and is refused.
    """

    validate_parameters(params, "material")
    node = tree.nodes.new(SURFACE_NODE)
    vector = None
    if flip_v:
        coordinates = tree.nodes.new("ShaderNodeTexCoord")
        flip = tree.nodes.new("ShaderNodeMapping")
        flip.vector_type = "POINT"
        flip.inputs["Location"].default_value = (0.0, 1.0, 0.0)
        flip.inputs["Scale"].default_value = (1.0, -1.0, 1.0)
        tree.links.new(coordinates.outputs["UV"], flip.inputs["Vector"])
        vector = flip.outputs["Vector"]

    def image_node(path: str, colorspace: str):
        image = bpy.data.images.load(str(Path(base_dir) / path), check_existing=True)
        image.colorspace_settings.name = _BLENDER_NAME_OF[colorspace]
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.image = image
        texture.extension = "REPEAT"
        if vector is not None:
            tree.links.new(vector, texture.inputs["Vector"])
        return texture

    def channels_of(texture):
        separate = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(texture.outputs["Color"], separate.inputs["Color"])
        return separate

    for key, value in params.items():
        if key.endswith("_colorspace"):
            continue
        if key.startswith("map_"):
            name = key[len("map_"):]
            if name in TANGENT_INPUTS:
                raise ConversionError(f"{key}: Blender's OpenPBR node has no texture-space tangent input; the map cannot be represented")
            texture = image_node(str(value), str(params.get(f"{key}_colorspace", "data")))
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
