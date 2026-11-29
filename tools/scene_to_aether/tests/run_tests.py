"""Standalone tests for the frontend-neutral IR and shared writer."""

from __future__ import annotations

import math
import sys
import tempfile
import tomllib
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOOLS))

from scene_to_aether import Camera, ConversionError, Face, Mesh, Node, Scene, write_scene  # noqa: E402
from scene_to_aether.format import format_value, unique_name  # noqa: E402
from scene_to_aether.subdivision import subdivide_mesh  # noqa: E402
from scene_to_aether.transform import matrix_to_trs, normalize_quaternion, trs_matrix  # noqa: E402


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    expect(format_value(True) == "true", "bool must precede int formatting")
    expect(format_value({"a": [1.0, 2.0]}) == "{ a = [1.0, 2.0] }", "inline table")
    used = set()
    expect(unique_name("same", used) == "same", "first unique name")
    expect(unique_name("same", used) == "same_2", "second unique name")
    expected_quaternion = normalize_quaternion((0.0, 0.0, math.sqrt(0.5), math.sqrt(0.5)))
    matrix = trs_matrix((1.0, 2.0, 3.0), expected_quaternion, (2.0, 3.0, 4.0))
    translate, rotate, scale = matrix_to_trs(matrix)
    expect(translate == (1.0, 2.0, 3.0) and
           all(abs(a - b) < 1e-7 for a, b in zip(scale, (2.0, 3.0, 4.0))),
           f"matrix TRS translation/scale: {translate} {scale}")
    expect(all(abs(a - b) < 1e-7 for a, b in zip(rotate, expected_quaternion)), "matrix quaternion order")

    boundary = Mesh("boundary", [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (0.0, 3.0, 0.0)],
                    [Face((0, 1, 2))])
    subdivide_mesh(boundary, 1)
    expect(len(boundary.positions) == 7 and len(boundary.faces) == 3, "triangle refinement counts")
    expect(boundary.positions[:3] == [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (0.0, 3.0, 0.0)],
           "OpenSubdiv edgeAndCorner boundary vertices stay fixed")

    cube = Mesh("cube",
                [(-1.0, 1.0, 1.0), (-1.0, -1.0, 1.0), (1.0, -1.0, 1.0), (1.0, 1.0, 1.0),
                 (1.0, 1.0, -1.0), (1.0, -1.0, -1.0), (-1.0, -1.0, -1.0), (-1.0, 1.0, -1.0)],
                [Face((0, 1, 2, 3)), Face((3, 2, 5, 4)), Face((4, 5, 6, 7)),
                 Face((7, 0, 3, 4)), Face((0, 1, 6, 7)), Face((6, 5, 2, 1))])
    subdivide_mesh(cube, 1)
    expect(len(cube.positions) == 26 and len(cube.faces) == 24, "published cube level one")
    subdivide_mesh(cube, 1)
    expect(len(cube.positions) == 98 and len(cube.faces) == 96, "published cube level two")

    seam = Mesh("seam", [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0),
                         (0.0, 1.0, 0.0), (2.0, 0.0, 0.0), (2.0, 1.0, 0.0)],
                [Face((0, 1, 2, 3), (0, 1, 2, 3)), Face((1, 4, 5, 2), (4, 5, 6, 7))],
                texcoords=[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)] * 2)
    subdivide_mesh(seam, 1)
    expect(len(seam.texcoords) == 18, "UV seam uses independent indexed topology")

    corner_uv = Mesh("corner_uv", [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0),
                                   (2.0, 3.0, 0.0), (-1.0, 2.0, 0.0)],
                     [Face((0, 1, 2, 3), (0, 1, 2, 3))],
                     texcoords=[(0.2, 0.4), (1.3, 0.1), (0.9, 1.7), (-0.3, 1.1)])
    authored_corners = list(corner_uv.texcoords)
    subdivide_mesh(corner_uv, 2)
    expect(corner_uv.texcoords[:4] == authored_corners,
           "cornersPlus1 single-face UV corners remain fixed through two levels")

    junction_uv = Mesh(
        "junction_uv", [(float(x), float(y), 0.0) for y in range(3) for x in range(3)],
        [Face((0, 1, 4, 3), (0, 1, 12, 3)), Face((1, 2, 5, 4), (1, 2, 5, 13)),
         Face((3, 4, 7, 6), (3, 14, 7, 6)), Face((4, 5, 8, 7), (15, 5, 8, 7))],
        texcoords=[(float(i), float(i + 1)) for i in range(16)])
    authored_junction = [junction_uv.texcoords[i] for i in (12, 13, 14, 15)]
    subdivide_mesh(junction_uv, 2)
    expect([junction_uv.texcoords[i] for i in (12, 13, 14, 15)] == authored_junction,
           "cornersPlus1 three-region UV junctions remain fixed")

    nonmanifold = Mesh("nonmanifold", [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
                                       (0.0, -1.0, 0.0), (0.0, 0.0, 1.0)],
                       [Face((0, 1, 2)), Face((1, 0, 3)), Face((0, 1, 4))])
    try:
        subdivide_mesh(nonmanifold, 1)
    except ConversionError:
        pass
    else:
        raise AssertionError("non-manifold subdivision was accepted")

    with tempfile.TemporaryDirectory() as temp:
        output = Path(temp) / "fixture.scene.toml"
        mesh = Mesh(
            name="quad",
            positions=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)],
            texcoords=[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)],
            normals=[(0.0, 0.0, 1.0)] * 4,
            faces=[Face((0, 1, 2, 3), (0, 1, 2, 3), (0, 1, 2, 3), "openpbr", "subset")],
        )
        scene = Scene(
            meshes=[mesh],
            nodes=[Node("quad", mesh="quad", material="openpbr", materials={"subset": "openpbr"},
                        matte=True)],
            camera=Camera((0.0, 0.0, -2.0), (0.0, 0.0, 0.0, 1.0), 40.0),
            material_libraries=["openpbr.materials.toml"],
            render={"samples_per_pixel": 16,
                    "environment_rotation": (0.0, 0.0, math.sqrt(0.5), math.sqrt(0.5))},
            tonemap={"tonemapper": "hable"},
        )
        write_scene(scene, output)
        document = tomllib.loads(output.read_text())
        expect(document["camera"]["vertical_field_of_view"] == 40.0, "camera FOV")
        expect(document["render"]["environment_rotation"] == [0.0, 0.0, math.sqrt(0.5), math.sqrt(0.5)],
               "environment rotation preserves xyzw component order")
        expect(document["mesh"][0]["bounds"]["max"] == [1.0, 1.0, 0.0], "bounds")
        expect(document["node"][0]["materials"] == {"subset": "openpbr", "openpbr": "openpbr"},
               "subset binding plus usemtl identity mapping")
        expect(document["node"][0]["matte"] is True, "matte node survives the shared writer")
        obj = (output.parent / "quad.obj").read_text().splitlines()
        expect(len([line for line in obj if line.startswith("f ")]) == 2, "quad fan triangulation")
        expect("f 1/1/1 2/2/2 3/3/3" in obj, "independent OBJ indices")
        expect("usemtl openpbr" in obj, "material slot")

        transition_mesh = Mesh(
            "transition",
            [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)],
            [Face((0, 1, 2), material="A", group="subset"), Face((0, 2, 3))],
        )
        transition_scene = Scene(
            meshes=[transition_mesh], nodes=[Node("transition", mesh="transition")],
            camera=Camera((0.0, 0.0, -2.0), (0.0, 0.0, 0.0, 1.0), 40.0),
        )
        write_scene(transition_scene, output.parent / "transition.scene.toml")
        transition_obj = (output.parent / "transition.obj").read_text().splitlines()
        expect("g transition" in transition_obj, "subset to ordinary group reset")
        expect("usemtl openpbr_default" in transition_obj, "bound to unbound material reset")

        mesh.faces[0] = Face((0, 1, 99))
        try:
            write_scene(scene, output)
        except ConversionError:
            pass
        else:
            raise AssertionError("corrupt position index was not rejected")
    print("scene_to_aether: 26 checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
