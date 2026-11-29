"""Command-line direct OpenUSD -> Aether conversion."""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import replace
from pathlib import Path

from scene_to_aether import ConversionError, bind_default_material, write_scene
from scene_to_aether.defaults import DEFAULT_LIBRARY, write_default_openpbr
from mtlx_to_aether import mtlx_to_toml as mtlx
from .scene import UsdImport, import_usd


def _variants(library: mtlx.MaterialLibrary) -> dict[str, dict[int | None, str]]:
    result: dict[str, dict[int | None, str]] = {}
    for material in library.materials:
        result.setdefault(material.source_name or material.name, {})[material.tile] = material.name
    return result


def _polygon_area(points: list[tuple[float, float]]) -> float:
    return abs(sum(points[i][0] * points[(i + 1) % len(points)][1] -
                   points[i][1] * points[(i + 1) % len(points)][0]
                   for i in range(len(points)))) * 0.5


def _clip_boundary(points: list[tuple[float, float]], axis: int, boundary: float,
                   keep_greater: bool) -> list[tuple[float, float]]:
    result = []
    for index, current in enumerate(points):
        previous = points[index - 1]
        current_inside = current[axis] >= boundary if keep_greater else current[axis] <= boundary
        previous_inside = previous[axis] >= boundary if keep_greater else previous[axis] <= boundary
        if current_inside != previous_inside:
            fraction = (boundary - previous[axis]) / (current[axis] - previous[axis])
            crossing = tuple(previous[component] + fraction * (current[component] - previous[component])
                             for component in range(2))
            result.append(crossing)
        if current_inside:
            result.append(current)
    return result


def _triangle_tile(points: list[tuple[float, float]], mesh_name: str) -> int:
    area = _polygon_area(points)
    if area == 0.0:
        raise ConversionError(f"{mesh_name}: degenerate UV triangle has no UDIM interior")
    center = tuple(sum(point[axis] for point in points) / 3.0 for axis in range(2))
    lower = (math.floor(center[0]), math.floor(center[1]))
    clipped = points
    for axis in range(2):
        clipped = _clip_boundary(clipped, axis, float(lower[axis]), True)
        clipped = _clip_boundary(clipped, axis, float(lower[axis] + 1), False)
    inside_area = _polygon_area(clipped) if len(clipped) >= 3 else 0.0
    if abs(area - inside_area) > max(area * 1.0e-9, 1.0e-30):
        raise ConversionError(f"{mesh_name}: UV triangle interior crosses a UDIM tile boundary")
    return 1001 + lower[0] + 10 * lower[1]


def _face_tile(mesh, face) -> int:
    uv = [mesh.texcoords[index] for index in face.texcoords]
    # Convert to USD's bottom-left coordinates before classifying the source tile.
    uv = [(point[0], 1.0 - point[1]) for point in uv]
    tiles = set()
    for corner in range(1, len(uv) - 1):
        tiles.add(_triangle_tile([uv[0], uv[corner], uv[corner + 1]], mesh.name))
    if len(tiles) != 1:
        raise ConversionError(f"{mesh.name}: polygon crosses UDIM tiles {sorted(tiles)}")
    return next(iter(tiles))


def _assign_variants(imported: UsdImport, libraries: list[mtlx.MaterialLibrary]) -> None:
    variants: dict[str, dict[int | None, str]] = {}
    for library in libraries:
        for source, entries in _variants(library).items():
            if source in variants:
                raise ConversionError(f"multiple MaterialX documents produce '{source}'")
            variants[source] = entries
    for mesh in imported.scene.meshes:
        tiled = False
        for index, face in enumerate(mesh.faces):
            source = face.material
            entries = variants.get(source)
            if not entries:
                continue
            if entries.keys() == {None}:
                mesh.faces[index] = replace(face, material=entries[None])
                continue
            if not face.texcoords:
                raise ConversionError(f"{mesh.name}: UDIM material '{source}' has no UV coordinates")
            tile = _face_tile(mesh, face)
            if tile not in entries:
                raise ConversionError(
                    f"{mesh.name}: {source} has no converted tile {tile}; available={sorted(entries)}"
                )
            mesh.faces[index] = replace(face, material=entries[tile])
            tiled = True
        if tiled:
            # Every face carries its resolved usemtl; an unresolved whole/subset fallback would
            # name a nonexistent un-tiled material and is therefore omitted.
            for node in imported.scene.nodes:
                if node.mesh == mesh.name:
                    node.material = ""
                    node.materials = {}


def convert_materials(imported: UsdImport, output_dir: Path, max_resolution: int | None = None,
                      force: bool = False, duplicate_inputs: str = "first") -> list[str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    libraries = []
    references = []
    for document in imported.documents:
        output = output_dir / "materials" / f"{document.source.stem}.materials.toml"
        if output.exists() and not force:
            raise ConversionError(f"material output exists (use --force): {output}")
        output.parent.mkdir(parents=True, exist_ok=True)
        library = mtlx.convert_document(
            document.source, output_dir=output.parent,
            texture_dir=output_dir / "textures", xml_root=document.root,
            max_resolution=max_resolution, duplicate_inputs=duplicate_inputs,
        )
        mtlx._write_material_library(library, output, document.source)
        libraries.append(library)
        references.append(f"materials/{output.name}")
    _assign_variants(imported, libraries)
    imported.scene.material_libraries.extend(references)
    return references


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="OpenUSD stage (.usd/.usda/.usdc/usdz)")
    parser.add_argument("output", type=Path, help="Output .scene.toml")
    parser.add_argument("--camera", help="Camera prim name or full path (required when ambiguous)")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--gate-width-mm", type=float,
                        help="Use this global camera gate and output aspect instead of the authored vertical aperture")
    parser.add_argument("--ev100", type=float, default=0.0)
    parser.add_argument("--exposure-compensation-ev", type=float)
    parser.add_argument("--uv-set", default="st")
    parser.add_argument("--refine", action="store_true",
                        help="Evaluate restricted Catmull-Clark refinement (no creases/holes; audited boundary rules)")
    parser.add_argument("--allow-unrefined", action="store_true",
                        help="Diagnostic only: export control cages instead of failing on subdivision")
    parser.add_argument("--arnold-visibility", action="store_true",
                        help="Honor primvars:arnold:visibility=0 in the ancestor chain")
    parser.add_argument("--flatten-world", action="store_true",
                        help="Bake exact static world matrices into geometry instead of editable TRS hierarchy (supports shear)")
    parser.add_argument("--matte-policy", choices=["preserve", "omit"], default="preserve",
                        help="Preserve opaque primary-ray matte holdouts; omit is for diagnostics only")
    parser.add_argument("--dome-policy", choices=["orient", "unoriented"], default="orient",
                        help="Preserve the composed dome rotation; unoriented is diagnostic only")
    parser.add_argument("--no-materials", action="store_true",
                        help="Export scene/material slot names only, without converting composed OpenPBR")
    parser.add_argument("--duplicate-inputs", choices=["first", "last", "error"], default="first",
                        help="Raw MaterialX duplicate policy: first matches MaterialX/OpenUSD; "
                             "last is explicit compatibility; error rejects duplicates")
    parser.add_argument("--material-library", action="append", default=[],
                        help="External OpenPBR library reference, repeatable")
    parser.add_argument("--max-resolution", type=int,
                        help="Uniformly limit every baked/source texture's longer side")
    parser.add_argument("--render-reference", default="")
    parser.add_argument("--tonemap-reference", default="")
    parser.add_argument("--tonemapper", choices=["aces", "agx", "reinhard", "hable"])
    parser.add_argument("--spp", type=int)
    parser.add_argument("--depth", type=int)
    parser.add_argument("--working-color-space",
                        choices=["lin_rec709_scene", "lin_rec2020_scene"])
    parser.add_argument("--environment-map")
    parser.add_argument("--environment-unit-nits", type=float)
    parser.add_argument("--force", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.refine and args.allow_unrefined:
        print("ERROR: --refine and --allow-unrefined are mutually exclusive")
        return 1
    if not args.input.exists():
        print(f"ERROR: input not found: {args.input}")
        return 1
    if args.output.exists() and not args.force:
        print(f"ERROR: output exists (use --force): {args.output}")
        return 1
    render = {"reference": args.render_reference} if args.render_reference else {}
    for key, value in (("samples_per_pixel", args.spp), ("max_depth", args.depth),
                       ("working_color_space", args.working_color_space),
                       ("environment_map", args.environment_map),
                       ("environment_unit_nits", args.environment_unit_nits)):
        if value is not None:
            render[key] = value
    tonemap = ({"reference": args.tonemap_reference} if args.tonemap_reference else
               {"tonemapper": args.tonemapper} if args.tonemapper else {})
    try:
        imported = import_usd(
            args.input, camera=args.camera, width=args.width, height=args.height,
            gate_width_mm=args.gate_width_mm, ev100=args.ev100,
            exposure_compensation_ev=args.exposure_compensation_ev,
            uv_set=args.uv_set, allow_unrefined=args.allow_unrefined, refine=args.refine,
            arnold_visibility=args.arnold_visibility, flatten_world=args.flatten_world,
            matte_policy=args.matte_policy, dome_policy=args.dome_policy,
            include_materials=not args.no_materials, duplicate_inputs=args.duplicate_inputs,
            render=render,
            tonemap=tonemap,
        )
        imported.scene.material_libraries.extend(args.material_library)
        if not args.no_materials:
            convert_materials(imported, args.output.parent, args.max_resolution,
                              args.force, args.duplicate_inputs)
        if bind_default_material(imported.scene):
            default_path = args.output.parent / DEFAULT_LIBRARY
            if default_path.exists() and not args.force:
                raise ConversionError(f"default material output exists (use --force): {default_path}")
            write_default_openpbr(default_path)
        written = write_scene(imported.scene, args.output)
        report = {
            "generator": "usd_to_aether/1", "source": str(args.input),
            "output": str(args.output), "meshes": len(imported.scene.meshes),
            "nodes": len(imported.scene.nodes), "lights": len(imported.scene.lights),
            "material_documents": len(imported.documents),
            "material_libraries": imported.scene.material_libraries,
            "allow_unrefined": args.allow_unrefined, "refine": args.refine,
            "flatten_world": args.flatten_world,
            "matte_policy": args.matte_policy, "dome_policy": args.dome_policy,
            "duplicate_inputs": args.duplicate_inputs,
            "duplicate_declarations": [
                duplicate.message()
                for document in imported.documents for duplicate in document.duplicates
            ],
            "written": [str(path) for path in written],
        }
        report_path = args.output.with_suffix(".conversion.json")
        report_path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
        print(json.dumps({key: value for key, value in report.items() if key != "written"}, indent=2))
        print(f"Wrote {len(written)} file(s); report: {report_path}")
        return 0
    except (ConversionError, mtlx.MaterialXError) as exc:
        print(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
