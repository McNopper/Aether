"""Tests for the shared OpenPBR Surface 1.1.2 table (`scene_to_aether.openpbr`).

The table is the one reference every frontend shares. It is pinned here against the two other
places that must agree with it: the defaults every converter writes (`scene_to_aether.defaults`)
and the keyword tables of the C++ loader (`src/aether/format/MaterialKwTables.hpp`).
"""

from __future__ import annotations

import math
import re
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))

from scene_to_aether import openpbr  # noqa: E402
from scene_to_aether.defaults import DEFAULT_VALUES  # noqa: E402
from scene_to_aether.format import ConversionError  # noqa: E402

CHECKS = 0


def expect(condition: bool, message: str) -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        raise AssertionError(message)


def refused(message: str, *fragments: str) -> None:
    expect(all(fragment in message for fragment in fragments), f"{message!r} does not name {fragments!r}")


def main() -> int:
    # The reference: 41 inputs, three lengths in OpenPBR's units, the luminance in nits.
    expect(len(openpbr.INPUTS) == 41, f"{len(openpbr.INPUTS)} inputs, not 41")
    lengths = {name: spec.unit for name, spec in openpbr.INPUTS.items() if spec.unit in (openpbr.CENTIMETRE, openpbr.MICROMETRE)}
    expect(lengths == {"transmission_depth": "cm", "subsurface_radius": "cm", "thin_film_thickness": "um"}, f"length units {lengths}")
    expect(openpbr.INPUTS["emission_luminance"].unit == openpbr.NIT, "the luminance is in nits")
    expect([name for name in openpbr.INPUTS if openpbr.INPUTS[name].kind == openpbr.VECTOR3] == [
        "geometry_normal", "geometry_tangent", "geometry_coat_normal", "geometry_coat_tangent"], "the four vector inputs")
    expect([name for name in openpbr.INPUTS if openpbr.INPUTS[name].kind == openpbr.BOOLEAN] == ["geometry_thin_walled"],
           "geometry_thin_walled is the one Boolean")

    # The defaults every converter writes are the table's defaults.
    table_defaults = {**openpbr.default_material(), "geometry_thin_walled": False}
    expect(set(DEFAULT_VALUES) == set(table_defaults), f"defaults differ in keys: {sorted(set(DEFAULT_VALUES) ^ set(table_defaults))}")
    for name, value in table_defaults.items():
        expect(DEFAULT_VALUES[name] == value, f"{name}: defaults module {DEFAULT_VALUES[name]!r}, table {value!r}")

    # The map keys are the C++ loader's texture keys: the same forty-one, each named after its input
    # (map_orm the one packed exception), and every input but the Boolean has one. clang-format wraps
    # the long entries, so the patterns tolerate any whitespace between the key and its target.
    header = (ROOT / "src" / "aether" / "format" / "MaterialKwTables.hpp").read_text(encoding="utf-8")
    cpp_keys = re.findall(r'\{"(map_\w+)",\s*&MaterialDesc::', header)
    cpp_colorspaces = [key[: -len("_colorspace")] for key in re.findall(r'\{"(map_\w+_colorspace)",\s*\{', header)]
    expect(len(cpp_keys) == 41 and sorted(cpp_keys) == sorted(cpp_colorspaces), "the C++ path and colorspace tables do not pair")
    expect(sorted(openpbr.MAP_SLOTS) == sorted(cpp_keys), f"table maps {sorted(openpbr.MAP_SLOTS)} != C++ {sorted(cpp_keys)}")
    expect(set(openpbr.INPUTS) - {"geometry_thin_walled"} == openpbr.TEXTURABLE, "every input but the Boolean takes a map")
    expect(len(openpbr.MAP_SLOTS) == 41, f"{len(openpbr.MAP_SLOTS)} map keys, not 41")
    expect(all(openpbr.input_of_map(f"map_{name}") == name for name in openpbr.TEXTURABLE), "map_<input> -> input")
    expect(openpbr.input_of_map("map_orm") == "orm" and openpbr.input_of_map("emission_as_light_source") is None, "map_orm and a non-map")
    expect("orm" not in openpbr.INPUTS and not ({"specular_roughness", "base_metalness"} - openpbr.TEXTURABLE), "the packed map's two inputs")
    expect("map_geometry_thin_walled" not in openpbr.MAP_SLOTS, "the Boolean geometry_thin_walled has no map")

    # The default colour space of every map is the same in Python and in the C++ TextureRef: sRGB
    # Rec.709 for a colour input, data for every other input and for the two color3 inputs that are
    # data (transmission_scatter, subsurface_radius_scale).
    desc = (ROOT / "src" / "aether" / "types" / "MaterialDesc.hpp").read_text(encoding="utf-8")
    cpp_defaults = dict(re.findall(r'TextureRef (map_\w+)\{"", TextureColorSpace::(\w+)\}', desc))
    tokens = {"Data": openpbr.DATA, "SrgbRec709Scene": openpbr.SRGB}
    expect(sorted(cpp_defaults) == sorted(openpbr.MAP_SLOTS), f"C++ TextureRef defaults {sorted(cpp_defaults)} cover every map key")
    for map_key, input_name in openpbr.MAP_SLOTS.items():
        if input_name == "orm":
            continue  # the packed map has no input; its C++ default is pinned with the data maps below
        expect(tokens.get(cpp_defaults.get(map_key, "")) == openpbr.default_colorspace(input_name),
               f"{map_key}: C++ default {cpp_defaults.get(map_key)}, table {openpbr.default_colorspace(input_name)}")
    expect(cpp_defaults.get("map_orm") == "Data", "map_orm is a data map")
    for input_name in ("base_color", "emission_color", "subsurface_color", "transmission_color",
                       "specular_color", "coat_color", "fuzz_color"):
        expect(openpbr.default_colorspace(input_name) == openpbr.SRGB, f"{input_name} is a colour map")
    for input_name in ("transmission_scatter", "subsurface_radius_scale", "base_weight", "specular_ior",
                       "coat_ior", "thin_film_thickness", "geometry_normal"):
        expect(openpbr.default_colorspace(input_name) == openpbr.DATA, f"{input_name} is a data map")

    # The sampling metadata of every map: the same keys, tokens and defaults in Python and in the C++
    # loader. The tokens are the `token == "..."` comparisons of the three parsers in
    # TextureSampling.hpp; the defaults are the member initializers of TextureRef in MaterialDesc.hpp;
    # the kinds are the suffixes of textureMetadataKinds in MaterialKwTables.hpp.
    sampling = (ROOT / "src" / "aether" / "types" / "TextureSampling.hpp").read_text(encoding="utf-8")
    for parser, tokens in (("Wrap", openpbr.WRAP_MODES), ("Filter", openpbr.TEXTURE_FILTERS),
                           ("Projection", openpbr.TEXTURE_PROJECTIONS)):
        body = re.search(r"parseTexture%s\([^)]*\)\s*noexcept\s*\{(.*?)\n\}" % parser, sampling, re.S)
        expect(body is not None, f"parseTexture{parser} not found")
        expect(tuple(re.findall(r'token == "(\w+)"', body.group(1))) == tokens, f"parseTexture{parser} tokens differ from {tokens}")
    cpp_kinds = re.findall(r'\{"(_\w+)",\s*\n?\s*"(\w+)",', header)
    expect(cpp_kinds == [(f"_{meta.key}", meta.key) for meta in openpbr.TEXTURE_METADATA.values()],
           f"C++ metadata kinds {cpp_kinds} != table {list(openpbr.TEXTURE_METADATA)}")
    expect([meta.key for meta in openpbr.TEXTURE_METADATA.values()] == [
        "uv_scale", "uv_rotation", "uv_translation", "wrap_u", "wrap_v", "filter", "projection"], "the seven metadata kinds")
    desc_defaults = dict(re.findall(r"Vec2 (uvScale|uvTranslation)\{([^}]*)\}", desc))
    cpp_floats = {name: tuple(float(v.strip().rstrip("Ff")) for v in text.split(",")) for name, text in desc_defaults.items()}
    expect(cpp_floats.get("uvScale") == openpbr.TEXTURE_METADATA["uv_scale"].default == (1.0, 1.0), f"uv_scale default {cpp_floats.get('uvScale')}")
    expect(cpp_floats.get("uvTranslation") == openpbr.TEXTURE_METADATA["uv_translation"].default == (0.0, 0.0), f"uv_translation default {cpp_floats.get('uvTranslation')}")
    cpp_rotation = re.search(r"float uvRotation = ([^;]+);", desc)
    expect(cpp_rotation is not None and float(cpp_rotation.group(1).rstrip("Ff")) == openpbr.TEXTURE_METADATA["uv_rotation"].default == 0.0, "uv_rotation default")
    enum_tokens = {"Repeat": "repeat", "Clamp": "clamp", "Border": "border", "Mirror": "mirror", "Linear": "linear",
                   "Nearest": "nearest", "UV": "uv", "Box": "box", "Sphere": "sphere", "Tube": "tube"}
    for field, meta_key in (("wrapU", "wrap_u"), ("wrapV", "wrap_v"), ("filter", "filter"), ("projection", "projection")):
        enum = re.search(rf"Texture\w+ {field} = Texture\w+::(\w+);", desc)
        expect(enum is not None and enum_tokens.get(enum.group(1)) == openpbr.TEXTURE_METADATA[meta_key].default,
               f"{field}: C++ default {enum.group(1) if enum else None}, table {openpbr.TEXTURE_METADATA[meta_key].default}")
    expect("std::vector<std::string> tags;" in desc, "MaterialDesc carries tags")
    expect(openpbr.default_texture_metadata("map_base_color") == {
        "map_base_color_uv_scale": (1.0, 1.0), "map_base_color_uv_rotation": 0.0, "map_base_color_uv_translation": (0.0, 0.0),
        "map_base_color_wrap_u": "repeat", "map_base_color_wrap_v": "repeat", "map_base_color_filter": "linear",
        "map_base_color_projection": "uv"}, "the identity lookup")
    expect(openpbr.texture_metadata_of("map_subsurface_radius_scale_uv_scale") == ("map_subsurface_radius_scale", openpbr.TEXTURE_METADATA["uv_scale"]),
           "the longest map key wins over a shorter prefix")
    expect(openpbr.texture_metadata_of("map_subsurface_radius_scale") is None, "a map key is not metadata")

    # Lengths change their unit only through the two conversions, and by the physical length.
    expect(math.isclose(openpbr.convert_length("transmission_depth", 2.0, "m"), 0.02, rel_tol=1.0e-12), "2 cm are 0.02 m")
    expect(math.isclose(openpbr.convert_length("thin_film_thickness", 0.5, "nm"), 500.0, rel_tol=1.0e-12), "0.5 um are 500 nm")
    expect(math.isclose(openpbr.convert_length("subsurface_radius", 1.0, "mm"), 10.0, rel_tol=1.0e-12), "1 cm are 10 mm")
    expect(openpbr.length_from_metres("transmission_depth", 0.02) == 2.0, "0.02 m are 2 cm")
    expect(openpbr.length_from_metres("thin_film_thickness", 5.0e-7) == 0.5, "5e-7 m are 0.5 um")
    for call in (lambda: openpbr.convert_length("specular_ior", 1.5, "m"), lambda: openpbr.convert_length("transmission_depth", 1.0, "inch"),
                 lambda: openpbr.length_from_metres("coat_ior", 1.0)):
        try:
            call()
        except ConversionError as error:
            expect("length" in str(error), str(error))
        else:
            raise AssertionError("a conversion that is not an OpenPBR length was accepted")

    # validate_parameters accepts exactly OpenPBR and names what it refuses.
    openpbr.validate_parameters(openpbr.default_material())
    good = {**openpbr.default_material(), "map_base_color": "a.png", "map_base_color_colorspace": "srgb_rec709_scene",
            "map_orm": "orm.png", "map_geometry_normal": "n.png", "map_specular_roughness": "r.png", "map_base_metalness": "m.png",
            "geometry_normal": [0.0, 0.6, 0.8], "geometry_tangent": [0.0, 0.0, 0.0]}
    openpbr.validate_parameters(good)
    # The maps of the inputs that had none: a path, and their colour-space key with its default.
    every_map = {f"map_{name}": f"{name}.png" for name in sorted(openpbr.TEXTURABLE)}
    every_map.update({f"map_{name}_colorspace": openpbr.default_colorspace(name) for name in sorted(openpbr.TEXTURABLE)})
    every_map["map_orm"] = "orm.png"
    openpbr.validate_parameters({**openpbr.default_material(), **every_map})
    openpbr.validate_parameters({"map_specular_color": "spec.png", "map_specular_color_colorspace": "lin_rec2020_scene",
                                 "map_subsurface_radius_scale": "radius.png", "map_subsurface_radius_scale_colorspace": "data",
                                 "map_thin_film_ior": "ior.exr"})
    for key, value in (
        ("emission_as_light_source", True), ("map_normal", "old.png"), ("map_opacity", "old.png"), ("specular_roughnes", 0.5),
        ("map_geometry_thin_walled", "x.png"), ("map_orm_colorspace", "srgb"), ("map_base_color_colorspace", "lin_rec709_scene_x"),
        ("map_base_color", ""), ("base_metalness", 1.5), ("coat_ior", 0.0), ("transmission_scatter_anisotropy", -1.5),
        ("geometry_thin_walled", 1), ("geometry_thin_walled", 1.0), ("base_color", [1.0, 1.0]), ("base_color", "red"),
        ("specular_ior", float("nan")), ("base_weight", float("inf")), ("geometry_tangent", [1.0, 0.0]),
        ("emission_luminance", -5.0), ("subsurface_radius", -1.0), ("map_geometry_opacity_colorspace", "palette"),
        ("map_specular_color", 1.0), ("map_specular_color_colorspace", 1.0), ("map_subsurface_radius_scale_colorspace", "srgb"),
    ):
        try:
            openpbr.validate_parameters({**openpbr.default_material(), key: value}, "material 'X'")
        except ConversionError as error:
            expect(key in str(error) or "colour space" in str(error), f"{key}: the refusal does not name the key: {error}")
        else:
            raise AssertionError(f"{key} = {value!r} was accepted")
    openpbr.validate_parameters({"geometry_normal": [0.0, 0.0, 0.0], "specular_ior": 1.0})  # the unperturbed vector; an IOR of 1

    # The sampling metadata of every map validates, with every token; so do the material's
    # description and tags. A bad token, a wrong type and a metadata key without its map are refused
    # by name, exactly like a bad colour space or an unknown input.
    every_meta = {f"{map_key}_{meta.key}": meta.default for map_key in sorted(openpbr.MAP_SLOTS) for meta in openpbr.TEXTURE_METADATA.values()}
    openpbr.validate_parameters(every_meta)
    openpbr.validate_parameters({"description": "Red checker ball with a clear coat", "tags": ["props", "checker"]})
    openpbr.validate_parameters({"tags": []})
    nondefault = {"map_base_color_uv_scale": [4.0, 2.0], "map_base_color_uv_rotation": -37.5, "map_base_color_uv_translation": [0.1, 0.9],
                  "map_base_color_wrap_u": "clamp", "map_base_color_wrap_v": "border", "map_orm_wrap_v": "mirror",
                  "map_base_color_filter": "nearest", "map_thin_film_ior_projection": "box", "map_orm_projection": "sphere",
                  "map_subsurface_radius_scale_projection": "tube"}
    openpbr.validate_parameters(nondefault)
    for token, meta_key in [(t, "wrap_u") for t in openpbr.WRAP_MODES] + [(t, "wrap_v") for t in openpbr.WRAP_MODES] + \
                          [(t, "filter") for t in openpbr.TEXTURE_FILTERS] + [(t, "projection") for t in openpbr.TEXTURE_PROJECTIONS]:
        openpbr.validate_parameters({"map_base_color": "c.png", f"map_base_color_{meta_key}": token})
    for key, value in (
        ("map_base_color_uv_scale", 2.0), ("map_base_color_uv_scale", [1.0]), ("map_base_color_uv_scale", [1.0, 2.0, 3.0]),
        ("map_base_color_uv_scale", [1.0, "x"]), ("map_base_color_uv_scale", float("nan")), ("map_base_color_uv_rotation", [10.0]),
        ("map_base_color_uv_rotation", "10"), ("map_base_color_uv_rotation", float("inf")), ("map_base_color_uv_translation", 0.5),
        ("map_base_color_wrap_u", "tile"), ("map_base_color_wrap_u", "Repeat"), ("map_base_color_wrap_u", 1),
        ("map_base_color_wrap_v", ["mirror"]), ("map_base_color_filter", "cubic"), ("map_base_color_filter", ["nearest"]),
        ("map_base_color_projection", "planar"), ("map_base_color_projection", {"kind": "box"}), ("map_orm_filter", "point"),
        ("map_bogus_uv_scale", [2.0, 2.0]), ("base_color_wrap_u", "clamp"), ("map_geometry_thin_walled_projection", "box"),
        ("description", 7), ("description", ["a", "b"]), ("tags", "props"), ("tags", 3), ("tags", ["props", 3]), ("tags", {"a": "b"}),
    ):
        try:
            openpbr.validate_parameters({**openpbr.default_material(), key: value}, "material 'X'")
        except ConversionError as error:
            expect(key in str(error), f"{key}: the refusal does not name the key: {error}")
        else:
            raise AssertionError(f"{key} = {value!r} was accepted")

    # A written library is the table it was written from, including the metadata keys, description and tags.
    materials = {"Plain": dict(openpbr.default_material()), "Name needs \"quotes\"": {"base_color": [0.1, 0.2, 0.3], "transmission_depth": 2.0},
                 "Textured": {"map_coat_color": "coat.png", "map_coat_color_colorspace": "srgb_rec709_scene",
                              "map_specular_ior": "ior.png", "map_subsurface_radius": "radius.exr",
                              "map_emission_luminance": "lum.png", "emission_luminance": 4.0},
                 "Tagged": {"description": "Red checker ball with a clear coat", "tags": ["props", "checker"],
                            "map_base_color": "checker.png", **nondefault}}
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "lib.materials.toml"
        openpbr.write_material_library(path, materials)
        loaded = tomllib.loads(path.read_text(encoding="utf-8"))
        expect(loaded["model"] == "openpbr" and loaded["colorspace"] == "lin_rec709_scene", "the library header")
        for name, params in materials.items():
            for key, value in params.items():
                expect(loaded[name][key] == value, f"{key}: written {loaded[name][key]!r}, table {value!r}")
        try:
            openpbr.write_material_library(path, {"Bad": {"emission_as_light_source": False}})
        except ConversionError as error:
            refused(str(error), "Bad", "emission_as_light_source")
        else:
            raise AssertionError("a renderer key was written")
    print(f"scene_to_aether.openpbr: {CHECKS} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
