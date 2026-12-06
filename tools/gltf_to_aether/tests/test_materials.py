"""Reusable synthetic glTF -> OpenPBR 1.1.2 material mapping fixtures.

No source-scene names, local paths, network inputs, third-party binaries or
object/material special cases. Temporary files only exercise URI resolution.
"""
from __future__ import annotations

import json
import math
import sys
import tempfile
import tomllib
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOOLS))
from scene_to_aether import ConversionError  # noqa: E402
from gltf_to_aether.materials import convert_material, spec_gloss_to_openpbr, write_material_library  # noqa: E402

CHECKS = 0


def expect(condition, message):
    global CHECKS
    CHECKS += 1
    if not condition:
        raise AssertionError(message)


TEXTURED_METAL = {
    "name": "Synthetic Metal", "normalTexture": {"index": 0}, "occlusionTexture": {"index": 1},
    "pbrMetallicRoughness": {"baseColorTexture": {"index": 2}, "metallicRoughnessTexture": {"index": 1}},
}
SOLID_TRANSMISSION = {
    "name": "Solid Transmission",
    "extensions": {"KHR_materials_transmission": {"transmissionFactor": 1},
                   "KHR_materials_volume": {"attenuationColor": [0.8, 0.8, 0.8], "thicknessFactor": 0.25}},
    "normalTexture": {"index": 3},
    "pbrMetallicRoughness": {"baseColorFactor": [1, 1, 0.8, 1], "metallicRoughnessTexture": {"index": 4}},
}
VOLUME_DIELECTRIC = {
    "name": "Volume Dielectric",
    "pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 1], "metallicFactor": 0, "roughnessFactor": 0},
    "extensions": {"KHR_materials_transmission": {"transmissionFactor": 1},
                   "KHR_materials_volume": {"attenuationColor": [0.9, 0.6, 0.1],
                                             "attenuationDistance": 0.2, "thicknessFactor": 2.0,
                                             "thicknessTexture": {"index": 5, "texCoord": 0}}},
}
SPEC_GLOSS_TEXTURED = {
    "name": "Specular Gloss Textured", "alphaMode": "OPAQUE",
    "extensions": {"KHR_materials_pbrSpecularGlossiness": {
        "diffuseFactor": [1.0, 1.0, 1.0, 1.0], "specularFactor": [1.0, 1.0, 1.0],
        "glossinessFactor": 0.5, "diffuseTexture": {"index": 2}, "specularGlossinessTexture": {"index": 3}}},
    "emissiveTexture": {"index": 0}, "normalTexture": {"index": 1},
}
MASKED_SPEC_GLOSS = {
    "name": "Masked Specular Gloss", "alphaMode": "MASK", "doubleSided": True,
    "extensions": {"KHR_materials_pbrSpecularGlossiness": {
        "diffuseFactor": [1.0, 1.0, 1.0, 1.0], "specularFactor": [0.1, 0.1, 0.1],
        "glossinessFactor": 0.3, "diffuseTexture": {"index": 6}}},
    "normalTexture": {"index": 7},
}
HDR_EMISSIVE = {
    "name": "HDR Emissive", "alphaMode": "OPAQUE", "emissiveFactor": [2.0, 4.0, 1.0],
    "pbrMetallicRoughness": {"baseColorFactor": [0.5, 0.5, 0.5, 1],
                              "metallicFactor": 0.0, "roughnessFactor": 0.4},
}


def prepare(root: Path, material: dict) -> tuple[dict, Path]:
    document = {"asset": {"version": "2.0"}, "materials": [material],
                "textures": [{"source": i} for i in range(8)],
                "images": [{"uri": f"tex_{i}.png"} for i in range(8)]}
    source = root / "source.gltf"
    source.write_text(json.dumps(document), encoding="utf-8")
    for i in range(8):
        (root / f"tex_{i}.png").write_bytes(b"fixture")
    return document, source


def main() -> int:
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        document, source = prepare(root, TEXTURED_METAL)
        metal = convert_material(document, source, 0, root)
        expect(metal.values["base_color"] == [1, 1, 1], "default base factor")
        expect(metal.values["base_metalness"] == 1.0 and metal.values["specular_roughness"] == 1.0,
               "default metal/rough factors")
        expect(metal.values["specular_ior"] == 1.5, "default OpenPBR IOR")
        expect(metal.direct_maps["map_base_color"] == "tex_2.png", "base texture")
        expect(metal.direct_maps["map_orm"] == "tex_1.png", "ORM texture")
        expect(metal.direct_maps["map_geometry_normal"] == "tex_0.png", "normal texture")
        expect(not metal.requests, "direct metal needs no bakes")
        expect(any(a["feature"] == "occlusionTexture" for a in metal.approximations), "AO approximation recorded")
        library = root / "metal.materials.toml"
        write_material_library([metal], library)
        parsed = tomllib.loads(library.read_text())
        expect(parsed["Synthetic Metal"]["map_orm_colorspace"] == "data", "written ORM data space")
        expect(parsed["Synthetic Metal"]["map_base_color_colorspace"] == "srgb_rec709_scene", "written base sRGB")

        # Generic MSFT_texture_dds and explicit same-stem fallback policies.
        document, source = prepare(root, TEXTURED_METAL)
        document["textures"][2]["extensions"] = {"MSFT_texture_dds": {"source": 7}}
        document["images"][7]["uri"] = "tex_7.dds"
        (root / "tex_7.dds").write_bytes(b"fixture")
        dds = convert_material(document, source, 0, root)
        expect(dds.direct_maps["map_base_color"] == "tex_7.dds", "MSFT DDS source")
        document, source = prepare(root, TEXTURED_METAL)
        (root / "tex_2.dds").write_bytes(b"fixture")
        fallback = convert_material(document, source, 0, root, prefer_dds=True)
        expect(fallback.direct_maps["map_base_color"] == "tex_2.dds", "explicit same-stem DDS fallback")

        document, source = prepare(root, SOLID_TRANSMISSION)
        solid = convert_material(document, source, 0, root)
        expect(solid.values["base_color"][2] == 0.8, "transmission base factor")
        expect(solid.values["transmission_weight"] == 1.0, "transmission")
        expect(solid.values["transmission_color"] == [0.8, 0.8, 0.8], "volume color")
        expect(solid.values["geometry_thin_walled"] is False, "solid volume")
        expect(solid.direct_maps["map_orm"] == "tex_4.png", "solid ORM")
        expect(any(a["feature"] == "KHR_materials_volume" for a in solid.approximations), "volume approximation")

        document, source = prepare(root, VOLUME_DIELECTRIC)
        volume = convert_material(document, source, 0, root)
        expect(volume.values["transmission_color"] == [0.9, 0.6, 0.1], "attenuation color")
        expect(volume.values["transmission_depth"] == 20.0,
           "attenuation distance: 0.2 glTF metres are 20 OpenPBR centimetres")
        expect(volume.values["base_metalness"] == 0 and volume.values["specular_roughness"] == 0,
               "smooth dielectric")
        expect(any(a["feature"] == "KHR_materials_volume.thicknessTexture" for a in volume.approximations),
               "thickness texture approximation visible")

        document, source = prepare(root, SPEC_GLOSS_TEXTURED)
        spec = convert_material(document, source, 0, root)
        expect([r.kind for r in spec.requests] == ["spec_gloss_base_and_orm"], "spec-gloss bake request")
        expect(spec.direct_maps["map_geometry_normal"] == "tex_1.png", "spec-gloss normal")
        expect(spec.direct_maps["map_emission_color"] == "tex_0.png", "spec-gloss emission")
        expect(any(a["feature"] == "KHR_materials_pbrSpecularGlossiness" for a in spec.approximations),
               "spec-gloss approximation visible")
        try:
            write_material_library([spec], root / "unbaked.materials.toml")
        except ConversionError as error:
            expect("spec_gloss_base_and_orm" in str(error), "unhandled bake diagnostic")
        else:
            raise AssertionError("spec-gloss texture operation was silently dropped")

        def baker(conversion, request, output_dir):
            return {f"map_{request.kind}": "generated.exr", f"map_{request.kind}_colorspace": "data"}

        baked_report = write_material_library([spec], root / "baked.materials.toml", baker)
        expect(baked_report["materials"][0]["bake_operations"] == ["spec_gloss_base_and_orm"], "bake report")
        expect("approximation" in (root / "baked.materials.report.json").read_text(), "approximation report file")

        document, source = prepare(root, MASKED_SPEC_GLOSS)
        masked = convert_material(document, source, 0, root)
        expect({r.kind for r in masked.requests} == {"spec_gloss_base_and_orm", "alpha_mask"}, "mask/spec requests")
        expect(any(a["feature"] == "doubleSided" for a in masked.approximations), "double-sided report")

        factored = {"name": "Factored Metal", "normalTexture": {"index": 0, "scale": 0.5},
                    "pbrMetallicRoughness": {"baseColorFactor": [0.5, 0.6, 0.7, 1],
                                              "baseColorTexture": {"index": 2},
                                              "metallicFactor": 0.25, "roughnessFactor": 0.75,
                                              "metallicRoughnessTexture": {"index": 1}}}
        document, source = prepare(root, factored)
        operations = convert_material(document, source, 0, root)
        expect({r.kind for r in operations.requests} == {"base_color_factor", "orm_factors", "normal_scale"},
               "generic factor and normal-scale bake requests")

        document, source = prepare(root, HDR_EMISSIVE)
        emissive = convert_material(document, source, 0, root)
        expect(emissive.values["emission_luminance"] == 4.0, "HDR emissive intensity")
        expect(emissive.values["emission_color"] == [0.5, 1.0, 0.25], "HDR emissive normalization")
        expect(any(a["feature"] == "out-of-core-range emissiveFactor" for a in emissive.approximations),
               "out-of-range emissive approximation")

        base, metalness = spec_gloss_to_openpbr([0.8, 0.8, 0.8], [0.04, 0.04, 0.04])
        expect(base == [0.8, 0.8, 0.8] and metalness == 0.0, "dielectric reconstruction known answer")
        base, metalness = spec_gloss_to_openpbr([0.0, 0.0, 0.0], [1.0, 1.0, 1.0])
        expect(all(math.isclose(component, 1.0, abs_tol=1.0e-15) for component in base) and
               math.isclose(metalness, 1.0, abs_tol=1.0e-15), "metal reconstruction known answer")

        document, source = prepare(root, TEXTURED_METAL)
        (root / "tex_2.png").unlink()
        try:
            convert_material(document, source, 0, root)
        except ConversionError as error:
            expect("Missing required texture" in str(error), "missing texture rejected")
        else:
            raise AssertionError("missing texture was accepted")
        unknown = {"name": "Unknown", "extensions": {"KHR_materials_not_real": {}}}
        document, source = prepare(root, unknown)
        try:
            convert_material(document, source, 0, root)
        except ConversionError as error:
            expect("no meaningful OpenPBR 1.1.2 approximation" in str(error), "unknown extension rejected")
        else:
            raise AssertionError("unknown material extension was accepted")
    print(f"gltf synthetic material fixtures: {CHECKS} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
