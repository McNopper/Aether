"""End-to-end Blender export of opacity_micromaps (`bake_opacity_micromaps=True`).

Run headless from the repository root (Blender 5.4 or newer, CPU only):

    blender --background --factory-startup --python-exit-code 1 --python tools/test_blender_omm.py

Checks:
  * default exports (option off) write no `opacity_micromaps` and no `g` lines (unchanged);
  * opt-in export bakes groups with `map_geometry_opacity` into `.micromap.toml` + `.omm`,
    keys `opacity_micromaps` by ObjImporter `g.name` with matching descriptor groups,
    and maps multi-material groups independently of non-cutout materials;
  * every descriptor passes `omm_bake.py --check` (source paths under `textures/` and
    material library resolve and re-bake identically);
  * non-PNG opacity textures are skipped with a warning without failing the export;
  * Aether's C++ `aether-validate` accepts the exported scenes.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

import bpy

TOOL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOL_DIR))
import blender_to_aether as b2a
import omm_bake as omm
from blender_to_aether import openpbr_materials as adapter

CHECKS = 0


def check(condition: object, message: str) -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        raise AssertionError(message)


def make_material(name: str, params: dict, base_dir: Path):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.node_tree.nodes.clear()
    output = mat.node_tree.nodes.new("ShaderNodeOutputMaterial")
    output.is_active_output = True
    surface = adapter.build_node(mat.node_tree, params, base_dir, flip_v=False)
    mat.node_tree.links.new(surface.outputs["BSDF"], output.inputs["Surface"])
    return mat


def write_checker_png(path: Path, size: int = 64, cell: int = 8) -> None:
    pixels = bytearray(size * size * 4)
    for y in range(size):
        for x in range(size):
            alpha = 255 if ((x // cell + y // cell) % 2 == 0) else 0
            i = (y * size + x) * 4
            pixels[i : i + 4] = bytes((255, 255, 255, alpha))
    path.write_bytes(omm.encode_png_rgba(size, size, bytes(pixels)))


def write_solid_jpg(path: Path) -> None:
    image = bpy.data.images.new("solid_jpg", 16, 16, alpha=False)
    try:
        image.pixels = [1.0, 1.0, 1.0, 1.0] * 256
        image.filepath_raw = str(path)
        image.file_format = "JPEG"
        image.save()
    finally:
        bpy.data.images.remove(image)


def build_scene(src: Path) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    write_checker_png(src / "cut.png")
    write_solid_jpg(src / "solid.jpg")

    cutout = make_material(
        "CutoutMat",
        {
            "base_color": [0.8, 0.2, 0.1],
            "map_geometry_opacity": "cut.png",
            "map_geometry_opacity_colorspace": "data",
        },
        src,
    )
    plain = make_material("PlainMat", {"base_color": [0.2, 0.6, 0.3]}, src)
    jpg_mat = make_material(
        "JpgMat",
        {
            "base_color": [0.9, 0.9, 0.2],
            "map_geometry_opacity": "solid.jpg",
            "map_geometry_opacity_colorspace": "data",
        },
        src,
    )

    bpy.ops.mesh.primitive_cube_add()
    card = bpy.context.object
    card.name = "Card"
    card.data.materials.append(cutout)

    bpy.ops.mesh.primitive_cube_add()
    mixed = bpy.context.object
    mixed.name = "Mixed"
    mixed.location = (3.0, 0.0, 0.0)
    mixed.data.materials.append(cutout)
    mixed.data.materials.append(plain)
    for i, poly in enumerate(mixed.data.polygons):
        poly.material_index = 0 if i < 3 else 1

    bpy.ops.mesh.primitive_cube_add()
    jpg_card = bpy.context.object
    jpg_card.name = "JpgCard"
    jpg_card.location = (-3.0, 0.0, 0.0)
    jpg_card.data.materials.append(jpg_mat)


def mesh_by_name(scene_doc: dict, name: str) -> dict:
    for mesh in scene_doc["mesh"]:
        if mesh["name"] == name:
            return mesh
    raise AssertionError(f"mesh {name!r} not in exported scene")


def validate_with_aether(scene_path: Path) -> None:
    build_dir = TOOL_DIR.parent / "build"
    exe = None
    for candidate in (build_dir / "aether-validate.exe", build_dir / "Release" / "aether-validate.exe"):
        if candidate.is_file():
            exe = candidate
            break
    if exe is None:
        print("aether-validate.exe not built - skipped C++ scene parse check")
        return
    proc = subprocess.run([str(exe), str(scene_path)], capture_output=True, text=True, check=False)
    check(proc.returncode == 0, f"aether-validate rejected {scene_path.name}: {proc.stdout}\n{proc.stderr}")


def main() -> None:
    b2a.register()
    with tempfile.TemporaryDirectory(prefix="blender_omm_") as temp:
        root = Path(temp)
        src = root / "src"
        src.mkdir()
        build_scene(src)

        # 1. Pass-to-pass default: option omitted -> no opacity_micromaps, no g lines in OBJ.
        default_dir = root / "default_out"
        default_dir.mkdir()
        default_path = default_dir / "scene.scene.toml"
        res = bpy.ops.export.aether_scene(
            filepath=str(default_path),
            include_camera=False,
            include_lights=False,
            material_libraries="",
            render_reference="preview",
            tonemap_reference="hable",
        )
        check(res == {"FINISHED"}, f"default export failed: {res}")
        default_doc = tomllib.loads(default_path.read_text(encoding="utf-8"))
        for mesh in default_doc["mesh"]:
            check("opacity_micromaps" not in mesh, f"default export unexpectedly set opacity_micromaps on {mesh}")
            obj_text = (default_dir / mesh["path"]).read_text(encoding="utf-8")
            check(
                not any(line.startswith("g ") for line in obj_text.splitlines()),
                f"default OBJ gained material groups for {mesh['path']}",
            )
        validate_with_aether(default_path)
        # Every material a face uses is in the report, exported, with the maps Aether reads; the
        # two-material object contributes both of its slots.
        report = json.loads((default_dir / "scene.scene.materials.report.json").read_text(encoding="utf-8"))
        check(
            sorted((entry["name"], entry["status"]) for entry in report["materials"])
            == [("CutoutMat", "exported"), ("JpgMat", "exported"), ("PlainMat", "exported")],
            f"materials report statuses unexpected: {report['materials']}",
        )
        opacity_maps = {entry["name"]: [t["map"] for t in entry["textures"]] for entry in report["materials"]}
        check(
            opacity_maps == {"CutoutMat": ["map_geometry_opacity"], "JpgMat": ["map_geometry_opacity"], "PlainMat": []},
            f"materials report maps unexpected: {opacity_maps}",
        )

        # 2. Opt-in baked export.
        out_dir = root / "omm_out"
        out_dir.mkdir()
        out_path = out_dir / "scene.scene.toml"
        res = bpy.ops.export.aether_scene(
            filepath=str(out_path),
            include_camera=False,
            include_lights=False,
            material_libraries="",
            render_reference="preview",
            tonemap_reference="hable",
            bake_opacity_micromaps=True,
            bake_opacity_micromap_level=2,
        )
        check(res == {"FINISHED"}, f"OMM export failed: {res}")
        doc = tomllib.loads(out_path.read_text(encoding="utf-8"))

        # Card (single cutout material, no usemtl): exactly one micromap group, node material fallback.
        card_mesh = mesh_by_name(doc, "Card")
        card_obj = out_dir / card_mesh["path"]
        card_groups = b2a._obj_importer_groups(card_obj)
        check(len(card_groups) == 1 and card_groups[0][1] == "", f"Card group shape unexpected: {card_groups}")
        check(
            card_mesh.get("opacity_micromaps") == {card_groups[0][0]: f"{card_obj.stem}_omm.micromap.toml"},
            f"Card opacity_micromaps mismatch: {card_mesh.get('opacity_micromaps')}",
        )

        # Mixed (two slots, one cutout + one plain): only the CutoutMat sub-mesh gets a micromap,
        # and its key is the `g.name` label while node `materials` keeps `usemtl` labels.
        mixed_mesh = mesh_by_name(doc, "Mixed")
        mixed_obj = out_dir / mixed_mesh["path"]
        mixed_groups = b2a._obj_importer_groups(mixed_obj)
        check(len(mixed_groups) == 2, f"Mixed expected 2 sub-meshes, got {mixed_groups}")
        cut_groups = [name for name, mat in mixed_groups if mat == "CutoutMat"]
        plain_groups = [name for name, mat in mixed_groups if mat == "PlainMat"]
        check(len(cut_groups) == 1 and len(plain_groups) == 1, f"Mixed material labels wrong: {mixed_groups}")
        mixed_omm = mixed_mesh.get("opacity_micromaps", {})
        check(set(mixed_omm) == {cut_groups[0]}, f"Mixed OMM keys must be only the cutout group: {mixed_omm}")
        check(plain_groups[0] not in mixed_omm, "plain group must not receive cutout micromap")

        mixed_node = next(n for n in doc["node"] if n.get("mesh") == "Mixed")
        check(
            set(mixed_node["materials"]) == {"CutoutMat", "PlainMat"},
            f"node materials bindings changed: {mixed_node['materials']}",
        )

        # JpgCard: non-PNG texture skipped cleanly, scene still valid.
        jpg_mesh = mesh_by_name(doc, "JpgCard")
        check("opacity_micromaps" not in jpg_mesh, f"JPG texture must not produce OMM: {jpg_mesh}")

        # Every referenced descriptor: Harmonia's exact contract (`ag.name == groupName` in that
        # file's groups) and sidecar `G` section, plus `omm_bake --check` re-bake equality.
        checked_descs: set[Path] = set()
        for mesh in doc["mesh"]:
            omm_map = mesh.get("opacity_micromaps")
            if not omm_map:
                continue
            obj_groups = {name for name, _ in b2a._obj_importer_groups(out_dir / mesh["path"])}
            for group_name, desc_rel in omm_map.items():
                check(group_name in obj_groups, f"key {group_name} is not a sub-mesh name of {mesh['name']}")
                desc_path = (out_dir / desc_rel).resolve()
                desc_doc = tomllib.loads(desc_path.read_text(encoding="utf-8"))
                desc_groups = {g["name"]: g for g in desc_doc["group"]}
                check(group_name in desc_groups, f"{desc_rel} lacks group {group_name}")
                parsed_omm = omm.parse_omm((desc_path.parent / desc_doc["data"]["file"]).resolve())
                check(
                    len(parsed_omm.groups.get(group_name, [])) == desc_groups[group_name]["triangle_count"],
                    f".omm record count mismatch for {group_name}",
                )
                if desc_path not in checked_descs:
                    checked_descs.add(desc_path)
                    rc = omm.main(["--check", str(desc_path), "--quiet"])
                    check(rc == 0, f"omm_bake --check reported drift on {desc_path.name} (rc={rc})")

        check(len(checked_descs) >= 2, f"expected distinct descriptors, got {len(checked_descs)}")
        validate_with_aether(out_path)

    print(f"blender_to_aether opacity micromaps: all {CHECKS} checks passed")


if __name__ == "__main__":
    main()
