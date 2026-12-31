"""Best OpenPBR Surface 1.1.2 approximation of glTF 2.0 materials.

Direct equivalents are used where available. Differing glTF lobes are explicit
approximations, never silent unrelated-material substitutions. Texture operations
that Aether cannot represent directly are returned as reusable bake requests; a
caller may supply a deterministic baker without putting scene-specific cases here.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote

from scene_to_aether.format import ConversionError, format_value


@dataclass
class TextureRequest:
    key: str
    kind: str
    sources: dict[str, Path]
    data: dict[str, Any]


@dataclass
class MaterialConversion:
    source_name: str
    values: dict[str, Any]
    direct_maps: dict[str, str]
    requests: list[TextureRequest] = field(default_factory=list)
    approximations: list[dict[str, str]] = field(default_factory=list)


def _brightness(color) -> float:
    return math.sqrt(0.299 * color[0] ** 2 + 0.587 * color[1] ** 2 + 0.114 * color[2] ** 2)


def _metalness(diffuse: float, specular: float, one_minus: float) -> float:
    if specular < 0.04:
        return 0.0
    a = 0.04
    b = diffuse * one_minus / (1.0 - a) + specular - 2.0 * a
    c = a - specular
    discriminant = max(b * b - 4.0 * a * c, 0.0)
    return min(1.0, max(0.0, (-b + math.sqrt(discriminant)) / (2.0 * a)))


def spec_gloss_to_openpbr(diffuse, specular) -> tuple[list[float], float]:
    """Deterministic best approximation of archived specular-glossiness.

    The metal-rough reconstruction is a general algorithm adapted from Donut;
    its use is reported for every converted source material. It is not a
    lossless glTF/OpenPBR equivalence claim. Donut's MIT copyright/permission
    notice is retained in DONUT-MIT-NOTICE.txt beside this module.
    """
    one_minus = 1.0 - max(specular)
    metal = _metalness(_brightness(diffuse), _brightness(specular), one_minus)
    epsilon = 1.0e-6
    from_diffuse = [c * one_minus / 0.96 / max(1.0 - metal, epsilon) for c in diffuse]
    from_specular = [specular[i] - 0.04 * (1.0 - metal) / max(metal, epsilon) for i in range(3)]
    blend = metal * metal
    base = [min(1.0, max(0.0, from_diffuse[i] * (1.0 - blend) + from_specular[i] * blend)) for i in range(3)]
    return base, metal


def _texture_path(document: dict, source: Path, texture_index: int, *, prefer_dds: bool) -> Path:
    texture = document["textures"][texture_index]
    dds = texture.get("extensions", {}).get("MSFT_texture_dds", {})
    image_index = dds.get("source") if isinstance(dds.get("source"), int) else texture.get("source")
    if not isinstance(image_index, int):
        raise ConversionError("Texture has no source image")
    image = document["images"][image_index]
    if "uri" not in image:
        raise ConversionError("Inline image requires an explicit decode/bake path")
    path = source.parent / PurePosixPath(unquote(image["uri"]))
    if (("MSFT_texture_dds" in texture.get("extensions", {})
         or (prefer_dds and path.suffix.lower() != ".dds")) and path.with_suffix(".dds").is_file()):
        path = path.with_suffix(".dds")
    if not path.is_file():
        raise ConversionError(f"Missing required texture: {path}")
    return path.resolve()


def _relative(path: Path, output_dir: Path) -> str:
    return Path(os.path.relpath(path, output_dir)).as_posix()


def _approx(conversion: MaterialConversion, feature: str, choice: str) -> None:
    conversion.approximations.append({"feature": feature, "choice": choice})


def convert_material(document: dict, source: Path, material_index: int, output_dir: Path,
                     *, prefer_dds: bool = False) -> MaterialConversion:
    material = document["materials"][material_index]
    name = material.get("name") or f"material_{material_index}"
    values: dict[str, Any] = {
        "base_weight": 1.0, "specular_weight": 1.0, "specular_ior": 1.5,
        "base_color": [1.0, 1.0, 1.0], "base_metalness": 0.0,
        "specular_roughness": 1.0, "geometry_opacity": 1.0,
        "emission_color": [0.0, 0.0, 0.0], "emission_luminance": 0.0,
    }
    result = MaterialConversion(name, values, {})

    def tex(key: str, texture_index: int, color_space: str) -> str:
        path = _texture_path(document, source, texture_index, prefer_dds=prefer_dds)
        result.direct_maps[key] = _relative(path, output_dir)
        result.direct_maps[key + "_colorspace"] = color_space
        return path

    extensions = material.get("extensions", {})
    spec_gloss = extensions.get("KHR_materials_pbrSpecularGlossiness")
    metal_rough = material.get("pbrMetallicRoughness", {})
    if spec_gloss is not None:
        diffuse_factor = spec_gloss.get("diffuseFactor", [1, 1, 1, 1])
        specular_factor = spec_gloss.get("specularFactor", [1, 1, 1])
        gloss = float(spec_gloss.get("glossinessFactor", 1.0))
        values["base_color"], values["base_metalness"] = spec_gloss_to_openpbr(diffuse_factor[:3], specular_factor)
        values["specular_roughness"] = 1.0 - gloss
        values["geometry_opacity"] = float(diffuse_factor[3])
        _approx(result, "KHR_materials_pbrSpecularGlossiness",
                "best OpenPBR 1.1.2 metal-rough approximation using the documented Donut reconstruction; not lossless glTF semantics")
        sources = {}
        if "diffuseTexture" in spec_gloss:
            sources["diffuse"] = _texture_path(document, source, spec_gloss["diffuseTexture"]["index"], prefer_dds=prefer_dds)
        if "specularGlossinessTexture" in spec_gloss:
            sources["specular_glossiness"] = _texture_path(document, source, spec_gloss["specularGlossinessTexture"]["index"], prefer_dds=prefer_dds)
        if sources:
            result.requests.append(TextureRequest("spec_gloss", "spec_gloss_base_and_orm", sources, {
                "diffuse_factor": diffuse_factor, "specular_factor": specular_factor,
                "glossiness_factor": gloss,
            }))
    else:
        base_factor = metal_rough.get("baseColorFactor", [1, 1, 1, 1])
        values["base_color"] = [float(v) for v in base_factor[:3]]
        values["base_metalness"] = float(metal_rough.get("metallicFactor", 1.0))
        values["specular_roughness"] = float(metal_rough.get("roughnessFactor", 1.0))
        values["geometry_opacity"] = float(base_factor[3])
        if "baseColorTexture" in metal_rough:
            index = metal_rough["baseColorTexture"]["index"]
            if any(float(v) != 1.0 for v in base_factor[:3]):
                path = _texture_path(document, source, index, prefer_dds=prefer_dds)
                result.requests.append(TextureRequest("base_factor", "base_color_factor", {"base": path},
                                                      {"factor": base_factor[:3]}))
            else:
                tex("map_base_color", index, "srgb_rec709_scene")
        if "metallicRoughnessTexture" in metal_rough:
            index = metal_rough["metallicRoughnessTexture"]["index"]
            if values["base_metalness"] != 1.0 or values["specular_roughness"] != 1.0:
                path = _texture_path(document, source, index, prefer_dds=prefer_dds)
                result.requests.append(TextureRequest("orm_factor", "orm_factors", {"orm": path}, {
                    "metalness_factor": values["base_metalness"], "roughness_factor": values["specular_roughness"],
                }))
            else:
                tex("map_orm", index, "data")

    ior = extensions.get("KHR_materials_ior")
    if ior is not None:
        values["specular_ior"] = float(ior.get("ior", 1.5))

    transmission = extensions.get("KHR_materials_transmission")
    if transmission is not None:
        factor = float(transmission.get("transmissionFactor", 0.0))
        values["transmission_weight"] = factor
        _approx(result, "KHR_materials_transmission",
                "OpenPBR 1.1.2 transmission weight; glTF and OpenPBR lobe/layer details may differ")
        if "transmissionTexture" in transmission:
            index = transmission["transmissionTexture"]["index"]
            if factor == 1.0:
                tex("map_transmission_weight", index, "data")
            else:
                path = _texture_path(document, source, index, prefer_dds=prefer_dds)
                result.requests.append(TextureRequest("transmission_factor", "transmission_factor", {"transmission": path},
                                                      {"factor": factor}))
    volume = extensions.get("KHR_materials_volume")
    if volume is not None:
        values["transmission_color"] = [float(v) for v in volume.get("attenuationColor", [1, 1, 1])]
        if "attenuationDistance" in volume:
            # glTF gives the distance in metres; OpenPBR's transmission_depth is a length in centimetres.
            values["transmission_depth"] = float(volume["attenuationDistance"]) * 100.0
        thickness = float(volume.get("thicknessFactor", 0.0))
        values["geometry_thin_walled"] = thickness == 0.0
        _approx(result, "KHR_materials_volume",
                "attenuation color/distance map to OpenPBR transmission color/depth; actual geometry supplies thickness")
        if "thicknessTexture" in volume:
            _approx(result, "KHR_materials_volume.thicknessTexture",
                    "thickness texture is not an OpenPBR 1.1.2 surface parameter; path-traced geometry thickness is used instead")

    if "normalTexture" in material:
        normal = material["normalTexture"]
        scale = float(normal.get("scale", 1.0))
        if scale == 1.0:
            tex("map_geometry_normal", normal["index"], "data")
        else:
            path = _texture_path(document, source, normal["index"], prefer_dds=prefer_dds)
            result.requests.append(TextureRequest("normal_scale", "normal_scale", {"normal": path}, {"scale": scale}))
    if "occlusionTexture" in material:
        _approx(result, "occlusionTexture", "not applied by the path-traced OpenPBR core; no baked AO multiplier")

    emissive = [float(v) for v in material.get("emissiveFactor", [0, 0, 0])]
    strength = extensions.get("KHR_materials_emissive_strength")
    if strength is not None:
        values["emission_color"] = emissive
        values["emission_luminance"] = float(strength.get("emissiveStrength", 1.0))
        _approx(result, "KHR_materials_emissive_strength", "strength becomes OpenPBR luminance in scene radiance units")
    elif any(v != 0.0 for v in emissive):
        intensity = max(emissive)
        values["emission_color"] = [v / intensity for v in emissive]
        values["emission_luminance"] = intensity
        if intensity > 1.0:
            _approx(result, "out-of-core-range emissiveFactor", "normalized color plus luminance preserves the numeric HDR radiance")
    if "emissiveTexture" in material:
        tex("map_emission_color", material["emissiveTexture"]["index"], "srgb_rec709_scene")

    alpha_mode = material.get("alphaMode", "OPAQUE")
    if alpha_mode == "OPAQUE":
        values["geometry_opacity"] = 1.0
    elif alpha_mode in {"MASK", "BLEND"}:
        base_texture = metal_rough.get("baseColorTexture") if spec_gloss is None else (spec_gloss or {}).get("diffuseTexture")
        if base_texture:
            index = base_texture["index"]
            path = _texture_path(document, source, index, prefer_dds=prefer_dds)
            result.requests.append(TextureRequest("opacity", "alpha_mask" if alpha_mode == "MASK" else "straight_alpha",
                                                  {"base": path}, {"cutoff": float(material.get("alphaCutoff", 0.5)),
                                                                   "scalar_opacity": values["geometry_opacity"]}))
        elif alpha_mode == "MASK":
            values["geometry_opacity"] = 1.0 if values["geometry_opacity"] >= float(material.get("alphaCutoff", 0.5)) else 0.0
    else:
        raise ConversionError(f"{name}: invalid alphaMode {alpha_mode}")
    if material.get("doubleSided"):
        _approx(result, "doubleSided", "OpenPBR path tracing shades both sides; this is not equated with thin-walled geometry")

    supported = {"KHR_materials_pbrSpecularGlossiness", "KHR_materials_ior", "KHR_materials_transmission",
                 "KHR_materials_volume", "KHR_materials_emissive_strength"}
    unknown = sorted(set(extensions) - supported)
    if unknown:
        raise ConversionError(f"{name}: no meaningful OpenPBR 1.1.2 approximation for material extensions {unknown}")
    return result


def write_material_library(conversions: list[MaterialConversion], output: Path,
                           baker: Callable[[MaterialConversion, TextureRequest, Path], dict[str, str]] | None = None) -> dict:
    lines = ['model = "openpbr"', 'colorspace = "lin_rec709_scene"', ""]
    report = {"schema_version": 1, "material_model": "OpenPBR Surface 1.1.2",
              "policy": "best approximation; direct equivalents where available", "materials": []}
    for conversion in conversions:
        params = dict(conversion.values)
        params.update(conversion.direct_maps)
        for request in conversion.requests:
            if baker is None:
                raise ConversionError(f"{conversion.source_name}: general texture operation '{request.kind}' requires a caller-supplied baker")
            params.update(baker(conversion, request, output.parent))
        lines.append("[" + json.dumps(conversion.source_name) + "]")
        lines.extend(f"{key} = {format_value(value)}" for key, value in params.items())
        lines.append("")
        report["materials"].append({"name": conversion.source_name,
                                    "approximations": conversion.approximations,
                                    "bake_operations": [request.kind for request in conversion.requests]})
    # Like write_scene and write_default_openpbr: create the output directory only after every
    # conversion passed above, so a refused one leaves nothing behind, not even a directory.
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8", newline="\n")
    report_path = output.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
