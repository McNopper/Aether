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

    # The map keys are the C++ loader's texture keys: the same eighteen, each named after its input.
    header = (ROOT / "src" / "aether" / "format" / "MaterialKwTables.hpp").read_text(encoding="utf-8")
    cpp_keys = re.findall(r'\{"(map_\w+)", &MaterialDesc::', header)
    cpp_colorspaces = [key[: -len("_colorspace")] for key in re.findall(r'\{"(map_\w+_colorspace)", \{', header)]
    expect(len(cpp_keys) == 18 and sorted(cpp_keys) == sorted(cpp_colorspaces), "the C++ path and colorspace tables do not pair")
    expect(sorted(openpbr.MAP_SLOTS) == sorted(cpp_keys), f"table maps {sorted(openpbr.MAP_SLOTS)} != C++ {sorted(cpp_keys)}")
    expect(all(openpbr.input_of_map(f"map_{name}") == name for name in openpbr.TEXTURABLE), "map_<input> -> input")
    expect(openpbr.input_of_map("map_orm") == "orm" and openpbr.input_of_map("emission_as_light_source") is None, "map_orm and a non-map")
    expect("orm" not in openpbr.INPUTS and not ({"specular_roughness", "base_metalness"} - openpbr.TEXTURABLE), "the packed map's two inputs")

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
    for key, value in (
        ("emission_as_light_source", True), ("map_normal", "old.png"), ("map_opacity", "old.png"), ("specular_roughnes", 0.5),
        ("map_coat_ior", "x.png"), ("map_orm_colorspace", "srgb"), ("map_base_color_colorspace", "lin_rec709_scene_x"),
        ("map_base_color", ""), ("base_metalness", 1.5), ("coat_ior", 0.0), ("transmission_scatter_anisotropy", -1.5),
        ("geometry_thin_walled", 1), ("geometry_thin_walled", 1.0), ("base_color", [1.0, 1.0]), ("base_color", "red"),
        ("specular_ior", float("nan")), ("base_weight", float("inf")), ("geometry_tangent", [1.0, 0.0]),
        ("emission_luminance", -5.0), ("subsurface_radius", -1.0), ("map_geometry_opacity_colorspace", "palette"),
    ):
        try:
            openpbr.validate_parameters({**openpbr.default_material(), key: value}, "material 'X'")
        except ConversionError as error:
            expect(key in str(error) or "colour space" in str(error), f"{key}: the refusal does not name the key: {error}")
        else:
            raise AssertionError(f"{key} = {value!r} was accepted")
    openpbr.validate_parameters({"geometry_normal": [0.0, 0.0, 0.0], "specular_ior": 1.0})  # the unperturbed vector; an IOR of 1

    # A written library is the table it was written from.
    materials = {"Plain": dict(openpbr.default_material()), "Name needs \"quotes\"": {"base_color": [0.1, 0.2, 0.3], "transmission_depth": 2.0}}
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
