"""The OpenPBR Surface 1.1.2 parameter reference as code - the one table every frontend shares.

OpenPBR Surface is the material model of the format (Aether README, Conventions): a material
parameter is an OpenPBR input with its OpenPBR name, type, default and unit. This module holds
that reference once, in the order and with the values of the specification's "Parameter reference"
page (OpenPBR Surface 1.1.2, tag v1.1.2, `parametrization.md.html`), and the rules that follow from
it:

* A value is stored verbatim. Lengths are OpenPBR's - centimetres, micrometres for the thin film -
  and a consumer converts to its own working unit with `convert_length`.
* A texture attaches to an input by name: the key is `map_` followed by the OpenPBR identifier
  (`MAP_SLOTS`). A bound texture replaces the input's value, as a connected image does in
  MaterialX. Each map carries its colour space (`<map>_colorspace`) and its sampling metadata
  (`TEXTURE_METADATA`: the UV transform, the wrap modes, the filter and the projection).
* `validate_parameters` accepts exactly that: OpenPBR inputs, their maps and the maps' colour
  spaces and sampling metadata, and the material's `description` and `tags`. There is no
  renderer-specific material parameter.

Standard library only, so it runs inside Blender's Python as well.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import NamedTuple

from .format import ConversionError, format_value, quote, write_toml

OPENPBR_VERSION = "1.1.2"

FLOAT, COLOR3, BOOLEAN, VECTOR3 = "float", "color3", "boolean", "vector3"

# OpenPBR's units as the specification names them. Lengths are world-space distances: "they are not
# affected by any scaling in the object's transform".
CENTIMETRE, MICROMETRE, NIT = "cm", "um", "nits"


class Input(NamedTuple):
    """One OpenPBR input: kind, the specification's default, its unit, and its allowed range.

    `minimum` / `maximum` are the inclusive bounds of the specification's range for one channel;
    None leaves that side unbounded. `minimum_exclusive` reproduces an open bound such as the
    (0, inf) of the IORs.
    """

    kind: str
    default: object  # float, (r, g, b), bool, or None for an unperturbed geometry vector
    unit: str | None
    minimum: float | None
    maximum: float | None
    minimum_exclusive: bool = False


_FALSE, _TRUE = False, True
_UNITLESS = None


INPUTS: dict[str, Input] = {
    # Base
    "base_weight": Input(FLOAT, 1.0, _UNITLESS, 0.0, 1.0),
    "base_color": Input(COLOR3, (0.8, 0.8, 0.8), _UNITLESS, 0.0, 1.0),
    "base_metalness": Input(FLOAT, 0.0, _UNITLESS, 0.0, 1.0),
    "base_diffuse_roughness": Input(FLOAT, 0.0, _UNITLESS, 0.0, 1.0),
    # Specular
    "specular_weight": Input(FLOAT, 1.0, _UNITLESS, 0.0, None),
    "specular_color": Input(COLOR3, (1.0, 1.0, 1.0), _UNITLESS, 0.0, 1.0),
    "specular_roughness": Input(FLOAT, 0.3, _UNITLESS, 0.0, 1.0),
    "specular_roughness_anisotropy": Input(FLOAT, 0.0, _UNITLESS, 0.0, 1.0),
    "specular_ior": Input(FLOAT, 1.5, _UNITLESS, 0.0, None, True),
    # Transmission
    "transmission_weight": Input(FLOAT, 0.0, _UNITLESS, 0.0, 1.0),
    "transmission_color": Input(COLOR3, (1.0, 1.0, 1.0), _UNITLESS, 0.0, 1.0),
    "transmission_depth": Input(FLOAT, 0.0, CENTIMETRE, 0.0, None),
    "transmission_scatter": Input(COLOR3, (0.0, 0.0, 0.0), _UNITLESS, 0.0, 1.0),
    "transmission_scatter_anisotropy": Input(FLOAT, 0.0, _UNITLESS, -1.0, 1.0),
    "transmission_dispersion_scale": Input(FLOAT, 0.0, _UNITLESS, 0.0, 1.0),
    "transmission_dispersion_abbe_number": Input(FLOAT, 20.0, _UNITLESS, 0.0, None, True),
    # Subsurface
    "subsurface_weight": Input(FLOAT, 0.0, _UNITLESS, 0.0, 1.0),
    "subsurface_color": Input(COLOR3, (0.8, 0.8, 0.8), _UNITLESS, 0.0, 1.0),
    "subsurface_radius": Input(FLOAT, 1.0, CENTIMETRE, 0.0, None),
    "subsurface_radius_scale": Input(COLOR3, (1.0, 0.5, 0.25), _UNITLESS, 0.0, 1.0),
    "subsurface_scatter_anisotropy": Input(FLOAT, 0.0, _UNITLESS, -1.0, 1.0),
    # Coat
    "coat_weight": Input(FLOAT, 0.0, _UNITLESS, 0.0, 1.0),
    "coat_color": Input(COLOR3, (1.0, 1.0, 1.0), _UNITLESS, 0.0, 1.0),
    "coat_roughness": Input(FLOAT, 0.0, _UNITLESS, 0.0, 1.0),
    "coat_roughness_anisotropy": Input(FLOAT, 0.0, _UNITLESS, 0.0, 1.0),
    "coat_ior": Input(FLOAT, 1.6, _UNITLESS, 0.0, None, True),
    "coat_darkening": Input(FLOAT, 1.0, _UNITLESS, 0.0, 1.0),
    # Fuzz
    "fuzz_weight": Input(FLOAT, 0.0, _UNITLESS, 0.0, 1.0),
    "fuzz_color": Input(COLOR3, (1.0, 1.0, 1.0), _UNITLESS, 0.0, 1.0),
    "fuzz_roughness": Input(FLOAT, 0.5, _UNITLESS, 0.0, 1.0),
    # Emission
    "emission_luminance": Input(FLOAT, 0.0, NIT, 0.0, None),
    "emission_color": Input(COLOR3, (1.0, 1.0, 1.0), _UNITLESS, 0.0, None),
    # Thin-film
    "thin_film_weight": Input(FLOAT, 0.0, _UNITLESS, 0.0, 1.0),
    "thin_film_thickness": Input(FLOAT, 0.5, MICROMETRE, 0.0, None),
    "thin_film_ior": Input(FLOAT, 1.4, _UNITLESS, 0.0, None, True),
    # Geometry. The four vectors default to the unperturbed normal / tangent of the geometry.
    "geometry_opacity": Input(FLOAT, 1.0, _UNITLESS, 0.0, 1.0),
    "geometry_thin_walled": Input(BOOLEAN, _FALSE, _UNITLESS, None, None),
    "geometry_normal": Input(VECTOR3, None, _UNITLESS, None, None),
    "geometry_tangent": Input(VECTOR3, None, _UNITLESS, None, None),
    "geometry_coat_normal": Input(VECTOR3, None, _UNITLESS, None, None),
    "geometry_coat_tangent": Input(VECTOR3, None, _UNITLESS, None, None),
}

# Inputs that take a texture in Aether: every input `MaterialKwTables.hpp` binds a map to (the
# shaders read one bindless slot per input, `GpuMaterial::textureIndices*`). OpenPBR marks every
# input texturable but its one Boolean; `geometry_thin_walled` has no map, and the table test pins
# this set against the C++ keyword tables.
TEXTURABLE = frozenset({
    # The consumer's original eighteen slots.
    "base_color",
    "base_metalness",
    "specular_roughness",
    "emission_color",
    "emission_luminance",
    "geometry_normal",
    "geometry_coat_normal",
    "geometry_tangent",
    "geometry_coat_tangent",
    "geometry_opacity",
    "coat_weight",
    "transmission_weight",
    "transmission_color",
    "transmission_scatter",
    "subsurface_color",
    "subsurface_weight",
    "fuzz_weight",
    # Every remaining input, in the order of the parameter reference.
    "base_weight",
    "base_diffuse_roughness",
    "specular_weight",
    "specular_color",
    "specular_roughness_anisotropy",
    "specular_ior",
    "transmission_depth",
    "transmission_scatter_anisotropy",
    "transmission_dispersion_scale",
    "transmission_dispersion_abbe_number",
    "subsurface_radius",
    "subsurface_radius_scale",
    "subsurface_scatter_anisotropy",
    "coat_color",
    "coat_roughness",
    "coat_roughness_anisotropy",
    "coat_ior",
    "coat_darkening",
    "fuzz_color",
    "fuzz_roughness",
    "thin_film_weight",
    "thin_film_thickness",
    "thin_film_ior",
})

# Colour spaces (ColorInterop interop IDs) a map is declared in.
SRGB, DATA = "srgb_rec709_scene", "data"
COLORSPACES = frozenset({SRGB, DATA, "lin_rec709_scene", "lin_rec2020_scene", "lin_ap1_scene"})

# color3 inputs that are colour data and never colour-converted: their maps are data maps.
DATA_COLORS = frozenset({"transmission_scatter", "subsurface_radius_scale"})

# Per-map sampling metadata (Aether README, Texture conventions). A key is `map_<input>` + `_` +
# `key`, for every map; the defaults are the identity lookup, the same as `TextureRef` in
# MaterialDesc.hpp. `kind` is the TOML type the key takes: two numbers, one number, or a token of
# `tokens`.
WRAP_MODES = ("repeat", "clamp", "border", "mirror")
TEXTURE_FILTERS = ("linear", "nearest")
TEXTURE_PROJECTIONS = ("uv", "box", "sphere", "tube")


class TextureMetadata(NamedTuple):
    key: str
    kind: str  # "float2" | "float" | "token"
    default: object
    tokens: tuple[str, ...] | None


TEXTURE_METADATA: dict[str, TextureMetadata] = {
    "uv_scale": TextureMetadata("uv_scale", "float2", (1.0, 1.0), None),
    "uv_rotation": TextureMetadata("uv_rotation", "float", 0.0, None),
    "uv_translation": TextureMetadata("uv_translation", "float2", (0.0, 0.0), None),
    "wrap_u": TextureMetadata("wrap_u", "token", "repeat", WRAP_MODES),
    "wrap_v": TextureMetadata("wrap_v", "token", "repeat", WRAP_MODES),
    "filter": TextureMetadata("filter", "token", "linear", TEXTURE_FILTERS),
    "projection": TextureMetadata("projection", "token", "uv", TEXTURE_PROJECTIONS),
}

# Material metadata next to the OpenPBR inputs and their maps: prose and labels a renderer never reads.
DESCRIPTION, TAGS = "description", "tags"


def default_colorspace(name: str) -> str:
    """The colour space a map of the OpenPBR input `name` is declared in when the file does not
    say: the sRGB Rec.709 encoding for a colour input, `data` for everything else. The same
    default as `TextureRef` in MaterialDesc.hpp."""

    return DATA if INPUTS[name].kind != COLOR3 or name in DATA_COLORS else SRGB


def default_texture_metadata(map_key: str) -> dict[str, object]:
    """The sampling metadata of a map when the file does not say, as `<map>_<key>` keys: the same
    defaults as `TextureRef` in MaterialDesc.hpp."""

    return {f"{map_key}_{meta.key}": meta.default for meta in TEXTURE_METADATA.values()}


# `map_<OpenPBR input>` -> the input it attaches to. The default colour space follows the input.
MAP_SLOTS: dict[str, str] = {f"map_{name}": name for name in TEXTURABLE}
# One packed map without an OpenPBR input: roughness in G, metalness in B of one texture, the form
# MaterialX graphs give `specular_roughness` and `base_metalness` from one image.
MAP_SLOTS["map_orm"] = "orm"

_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_LENGTH_METRES = {"m": 1.0, "cm": 0.01, "mm": 0.001, "um": 1.0e-6, "nm": 1.0e-9}


def input_of_map(map_key: str) -> str | None:
    """The OpenPBR input a `map_*` key attaches to, `"orm"` for the packed map, or None for a key
    that is not a map."""

    return MAP_SLOTS.get(map_key)


def texture_metadata_of(key: str) -> tuple[str, TextureMetadata] | None:
    """The map and the metadata kind a `<map>_<key>` parameter names, or None for a key that is not
    a map's metadata. The map is a key of `MAP_SLOTS`; a metadata key without its map is none."""

    for map_key in MAP_SLOTS:
        if key.startswith(map_key + "_") and key[len(map_key) + 1:] in TEXTURE_METADATA:
            return map_key, TEXTURE_METADATA[key[len(map_key) + 1:]]
    return None


def convert_length(name: str, value: float, to_unit: str) -> float:
    """An OpenPBR length input (`transmission_depth`, `subsurface_radius`, `thin_film_thickness`)
    converted verbatim-stored value into `to_unit` (m, cm, mm, um, nm)."""

    spec = INPUTS.get(name)
    if spec is None or spec.unit not in (CENTIMETRE, MICROMETRE):
        raise ConversionError(f"{name} is not an OpenPBR length input")
    if to_unit not in _LENGTH_METRES:
        raise ConversionError(f"unknown length unit {to_unit!r}")
    return float(value) * _LENGTH_METRES[spec.unit] / _LENGTH_METRES[to_unit]


def length_from_metres(name: str, value: float) -> float:
    """The other direction: a length in metres as the OpenPBR length input `name` stores it."""

    spec = INPUTS.get(name)
    if spec is None or spec.unit not in (CENTIMETRE, MICROMETRE):
        raise ConversionError(f"{name} is not an OpenPBR length input")
    return float(value) / _LENGTH_METRES[spec.unit]


def _check_finite(where: str, value: object) -> None:
    numbers = value if isinstance(value, (list, tuple)) else (value,)
    for number in numbers:
        if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number):
            raise ConversionError(f"{where}: {value!r} is not a finite number")


def _check_range(where: str, name: str, value: object) -> None:
    spec = INPUTS[name]
    numbers = value if isinstance(value, (list, tuple)) else (value,)
    for number in numbers:
        too_low = spec.minimum is not None and (number <= spec.minimum if spec.minimum_exclusive else number < spec.minimum)
        too_high = spec.maximum is not None and number > spec.maximum
        if too_low or too_high:
            low = f"{'(' if spec.minimum_exclusive else '['}{spec.minimum}"
            high = "inf)" if spec.maximum is None else f"{spec.maximum}]"
            raise ConversionError(f"{where}: {name} = {number!r} is outside the OpenPBR range {low}, {high}")


def _check_texture_metadata(key: str, value: object, meta: TextureMetadata, where: str) -> None:
    """One `<map>_<key>` sampling-metadata parameter: two finite numbers, one finite number, or a
    token of the kind's tokens."""

    if meta.kind == "token":
        if value not in meta.tokens:
            raise ConversionError(f"{where}: {key} = {value!r} is not one of {', '.join(meta.tokens)}")
        return
    shape = "two numbers" if meta.kind == "float2" else "one number"
    if meta.kind == "float2":
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise ConversionError(f"{where}: {key} must be {shape}")
    elif isinstance(value, (list, tuple)):
        raise ConversionError(f"{where}: {key} must be {shape}")
    _check_finite(f"{where}: {key}", value)


def validate_parameters(params: Mapping[str, object], where: str = "material") -> None:
    """Accept exactly OpenPBR: inputs with a value of their type inside their range, `map_<input>`
    file paths, the maps' `map_<input>_colorspace` tokens and `map_<input>_<key>` sampling
    metadata, and the material's `description` and `tags`. Anything else is a ConversionError that
    names the key, so a renderer-specific or misspelled parameter can never pass silently."""

    for key, value in params.items():
        if key.endswith("_colorspace"):
            map_key = key[: -len("_colorspace")]
            if map_key not in MAP_SLOTS:
                raise ConversionError(f"{where}: unknown key {key!r}: {map_key!r} is not a map")
            if value not in COLORSPACES:
                raise ConversionError(f"{where}: {key} = {value!r} is not a colour space token")
            continue
        metadata = texture_metadata_of(key)
        if metadata is not None:
            _check_texture_metadata(key, value, metadata[1], where)
            continue
        if key in MAP_SLOTS:
            if not isinstance(value, str) or not value:
                raise ConversionError(f"{where}: {key} must be a file path")
            continue
        if key == DESCRIPTION:
            if not isinstance(value, str):
                raise ConversionError(f"{where}: {key} must be a string")
            continue
        if key == TAGS:
            if not isinstance(value, (list, tuple)) or not all(isinstance(tag, str) for tag in value):
                raise ConversionError(f"{where}: {key} must be an array of strings")
            continue
        spec = INPUTS.get(key)
        if spec is None:
            raise ConversionError(f"{where}: unknown key {key!r}: not an OpenPBR Surface {OPENPBR_VERSION} input")
        if spec.kind == BOOLEAN:
            if not isinstance(value, bool):
                raise ConversionError(f"{where}: {key} must be a Boolean")
            continue
        _check_finite(f"{where}: {key}", value)
        if spec.kind in (COLOR3, VECTOR3):
            if not isinstance(value, (list, tuple)) or len(value) != 3:
                raise ConversionError(f"{where}: {key} must be three numbers")
            if spec.kind == VECTOR3 and all(v == 0 for v in value):
                continue  # the unperturbed geometry vector
        elif isinstance(value, (list, tuple)):
            raise ConversionError(f"{where}: {key} must be one number")
        _check_range(where, key, value)


def default_material() -> dict[str, object]:
    """The OpenPBR Surface defaults of every value input, in the specification's order."""

    return {name: (list(spec.default) if spec.kind in (COLOR3, VECTOR3) else spec.default)
            for name, spec in INPUTS.items() if spec.default is not None}


def material_table_name(name: str) -> str:
    return name if _BARE_KEY.fullmatch(name) else quote(name)


def write_material_library(path, materials: Mapping[str, Mapping[str, object]], colorspace: str = "lin_rec709_scene") -> None:
    """Write an OpenPBR material library after validating every parameter of every material."""

    lines = [f"model = {quote('openpbr')}", f"colorspace = {quote(colorspace)}", ""]
    for name, params in materials.items():
        validate_parameters(params, f"material {name!r}")
        lines.append(f"[{material_table_name(name)}]")
        lines.extend(f"{key} = {format_value(value)}" for key, value in params.items())
        lines.append("")
    write_toml(path, lines)


__all__ = [
    "CENTIMETRE", "COLOR3", "COLORSPACES", "DATA", "DATA_COLORS", "DESCRIPTION", "FLOAT", "INPUTS", "MAP_SLOTS",
    "MICROMETRE", "NIT", "OPENPBR_VERSION", "SRGB", "TAGS", "TEXTURABLE", "TEXTURE_FILTERS", "TEXTURE_METADATA",
    "TEXTURE_PROJECTIONS", "VECTOR3", "WRAP_MODES", "ConversionError", "Input", "TextureMetadata",
    "convert_length", "default_colorspace", "default_material", "default_texture_metadata", "input_of_map",
    "length_from_metres", "material_table_name", "texture_metadata_of", "validate_parameters",
    "write_material_library",
]
