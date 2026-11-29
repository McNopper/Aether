"""Direct OpenUSD scene import into the frontend-neutral Aether IR."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux

from scene_to_aether import Camera, ConversionError, Light, Node, Scene
from scene_to_aether.format import unique_name
from scene_to_aether.transform import assert_same_matrix, compose_trs
from .documents import MaterialDocument, composed_material_documents
from .geometry import bake_world_transform, read_mesh
from .transforms import matrix_to_aether, matrix_to_trs


@dataclass
class UsdImport:
    scene: Scene
    documents: list[MaterialDocument]
    stage: Usd.Stage


def _hidden(prim, time: Usd.TimeCode, arnold_visibility: bool) -> bool:
    if str(UsdGeom.Imageable(prim).ComputeVisibility(time)) == "invisible":
        return True
    if arnold_visibility:
        cursor = prim
        while cursor:
            value = cursor.GetAttribute("primvars:arnold:visibility").Get()
            if value == 0:
                return True
            cursor = cursor.GetParent()
    return False


def _camera(stage: Usd.Stage, cache: UsdGeom.XformCache, selector: str | None,
            meters_per_unit: float, width: int, height: int, gate_width_mm: float | None,
            ev100: float, exposure_compensation_ev: float | None) -> Camera:
    cameras = [prim for prim in stage.Traverse() if prim.IsA(UsdGeom.Camera)]
    matches = [prim for prim in cameras if not selector or prim.GetName() == selector or
               prim.GetPath().pathString == selector]
    if selector is None and len(cameras) == 1:
        matches = cameras
    if len(matches) != 1:
        raise ConversionError(
            f"select exactly one camera with --camera; matches={len(matches)}, "
            f"available={[prim.GetPath().pathString for prim in cameras]}"
        )
    prim = matches[0]
    camera = UsdGeom.Camera(prim)
    if str(camera.GetProjectionAttr().Get()) != "perspective":
        raise ConversionError(f"{prim.GetPath()}: only perspective cameras are supported")
    if width <= 0 or height <= 0:
        raise ConversionError("camera output width and height must be positive")
    focal = float(camera.GetFocalLengthAttr().Get())
    vertical_aperture = float(camera.GetVerticalApertureAttr().Get())
    if gate_width_mm is not None:
        if gate_width_mm <= 0.0:
            raise ConversionError("--gate-width-mm must be positive")
        vertical_aperture = gate_width_mm * height / width
    if focal <= 0.0 or vertical_aperture <= 0.0:
        raise ConversionError(f"{prim.GetPath()}: focal length and aperture must be positive")
    translate, rotate, _ = matrix_to_trs(
        cache.GetLocalToWorldTransform(prim), meters_per_unit=meters_per_unit,
        name=prim.GetPath().pathString,
    )
    focus = float(camera.GetFocusDistanceAttr().Get() or 0.0) * meters_per_unit
    fstop = float(camera.GetFStopAttr().Get() or 0.0)
    lens_radius = focal / (2.0 * fstop) / 1000.0 if fstop > 0.0 else None
    if exposure_compensation_ev is None:
        exposure_scale = float(camera.ComputeLinearExposureScale())
        if not math.isfinite(exposure_scale) or exposure_scale <= 0.0:
            raise ConversionError(f"{prim.GetPath()}: invalid composed camera exposure scale {exposure_scale}")
        if exposure_scale != 1.0:
            exposure_compensation_ev = math.log2(exposure_scale)
    return Camera(
        translate=translate, rotate=rotate,
        vertical_field_of_view=math.degrees(2.0 * math.atan(vertical_aperture / (2.0 * focal))),
        ev100=ev100, exposure_compensation_ev=exposure_compensation_ev,
        lens_radius=lens_radius, focus_distance=focus if focus > 0.0 else None,
    )


def _light(stage: Usd.Stage, prim, cache: UsdGeom.XformCache,
           meters_per_unit: float) -> Light | None:
    api = UsdLux.LightAPI(prim)
    intensity = float(api.GetIntensityAttr().Get() or 0.0)
    exposure = float(api.GetExposureAttr().Get() or 0.0)
    power = intensity * math.pow(2.0, exposure)
    if power == 0.0:
        return None
    if not math.isfinite(power) or power < 0.0:
        raise ConversionError(f"{prim.GetPath()}: invalid light intensity/exposure")
    if api.GetEnableColorTemperatureAttr().Get():
        raise ConversionError(f"{prim.GetPath()}: color-temperature conversion is not implemented")
    color_value = api.GetColorAttr().Get()
    color = tuple(float(v) for v in color_value) if color_value is not None else (1.0, 1.0, 1.0)
    if any(not math.isfinite(v) or v < 0.0 for v in color):
        raise ConversionError(f"{prim.GetPath()}: invalid light color")
    if prim.HasAPI(UsdLux.ShapingAPI):
        if not prim.IsA(UsdLux.SphereLight):
            raise ConversionError(f"{prim.GetPath()}: shaping is only converted for sphere/spot lights")
        shaping = UsdLux.ShapingAPI(prim)
        focus = float(shaping.GetShapingFocusAttr().Get() or 0.0)
        tint = shaping.GetShapingFocusTintAttr().Get()
        tint = tuple(float(v) for v in tint) if tint is not None else (0.0, 0.0, 0.0)
        ies = shaping.GetShapingIesFileAttr().Get()
        angle_scale = float(shaping.GetShapingIesAngleScaleAttr().Get() or 0.0)
        ies_normalize = bool(shaping.GetShapingIesNormalizeAttr().Get())
        if focus != 0.0 or tint != (0.0, 0.0, 0.0) or (ies is not None and ies.path) or angle_scale != 0.0 or ies_normalize:
            raise ConversionError(
                f"{prim.GetPath()}: unsupported shaping focus/tint/IES feature is authored"
            )
    world = cache.GetLocalToWorldTransform(prim)
    if prim.IsA(UsdLux.RectLight):
        translate, rotate, scale = matrix_to_trs(
            world, meters_per_unit=meters_per_unit, name=prim.GetPath().pathString,
        )
    else:
        position = world.ExtractTranslation()
        translate = tuple(float(value) * meters_per_unit for value in position)
        if prim.IsA(UsdLux.DistantLight) or prim.HasAPI(UsdLux.ShapingAPI):
            direction_value = world.TransformDir(Gf.Vec3d(0.0, 0.0, -1.0))
            direction = tuple(float(value) for value in direction_value)
            length = math.sqrt(sum(value * value for value in direction))
            if length <= 0.0 or not math.isfinite(length):
                raise ConversionError(f"{prim.GetPath()}: degenerate light direction")
            direction = tuple(value / length for value in direction)
            rotation = Gf.Rotation(Gf.Vec3d(0.0, 0.0, -1.0), Gf.Vec3d(direction)).GetQuaternion()
            imaginary = rotation.GetImaginary()
            rotate = (float(imaginary[0]), float(imaginary[1]), float(imaginary[2]),
                      float(rotation.GetReal()))
        else:
            rotate = (0.0, 0.0, 0.0, 1.0)
        scale = (1.0, 1.0, 1.0)
    common = {"name": prim.GetName(), "translate": translate, "rotate": rotate,
              "color": color, "color_space": "lin_rec709_scene"}
    if prim.IsA(UsdLux.DistantLight):
        return Light(**common, type="directional", intensity=power, unit="lux")
    if prim.IsA(UsdLux.RectLight):
        rect = UsdLux.RectLight(prim)
        width = float(rect.GetWidthAttr().Get()) * abs(scale[0]) * meters_per_unit
        height = float(rect.GetHeightAttr().Get()) * abs(scale[1]) * meters_per_unit
        if width <= 0.0 or height <= 0.0:
            raise ConversionError(f"{prim.GetPath()}: rect light has a degenerate world size")
        normalize = bool(rect.GetNormalizeAttr().Get())
        # Preserve the stage's radiance after converting its area to square metres.
        nit = power * meters_per_unit**2 / (width * height) if normalize else power
        return Light(**common, type="rect", intensity=nit, unit="nit",
                     half_extents=[width * 0.5, height * 0.5])
    if prim.IsA(UsdLux.SphereLight):
        sphere = UsdLux.SphereLight(prim)
        if not sphere.GetNormalizeAttr().Get():
            raise ConversionError(
                f"{prim.GetPath()}: non-normalized sphere/point intensity needs an explicit radiance conversion"
            )
        # USD normalize: radiance=I/(4*pi*r_stage^2); far-field candela in stage units is I/4.
        # Converting distances to metres multiplies that intensity by metersPerUnit^2 to preserve
        # irradiance. The radius cancels from the normalized far-field expression.
        candela = power * 0.25 * meters_per_unit**2
        if prim.HasAPI(UsdLux.ShapingAPI):
            spot = UsdLux.ShapingAPI(prim)
            outer = math.radians(float(spot.GetShapingConeAngleAttr().Get()))
            softness = float(spot.GetShapingConeSoftnessAttr().Get())
            if outer <= 0.0 or outer > math.pi * 0.5:
                raise ConversionError(f"{prim.GetPath()}: invalid spot cone angle")
            inner = math.acos(1.0 - (1.0 - softness) * (1.0 - math.cos(outer)))
            return Light(**common, type="spot", intensity=candela, unit="candela",
                         inner_angle=math.degrees(inner), outer_angle=math.degrees(outer))
        return Light(**common, type="point", intensity=candela, unit="candela")
    raise ConversionError(f"{prim.GetPath()}: unsupported USD light type {prim.GetTypeName()}")


def _import_dome(scene: Scene, prim, cache: UsdGeom.XformCache, policy: str) -> None:
    dome = UsdLux.DomeLight(prim)
    texture_format = str(dome.GetTextureFormatAttr().Get() or "latlong")
    if texture_format != "latlong":
        raise ConversionError(f"{prim.GetPath()}: unsupported dome texture format '{texture_format}'")
    pole_axis = str(prim.GetAttribute("poleAxis").Get() or "scene")
    if pole_axis not in {"scene", "Y"}:
        raise ConversionError(f"{prim.GetPath()}: unsupported dome poleAxis '{pole_axis}' on a Y-up stage")
    texture = dome.GetTextureFileAttr().Get()
    if texture is None or not texture.path:
        return
    if "environment_map" in scene.render:
        raise ConversionError(f"{prim.GetPath()}: multiple textured dome lights are not one environment")
    if dome.GetColorAttr().Get() is not None:
        color = tuple(float(v) for v in dome.GetColorAttr().Get())
        if color != (1.0, 1.0, 1.0):
            raise ConversionError(f"{prim.GetPath()}: dome color tint has no Aether environment field")
    world = cache.GetLocalToWorldTransform(prim)
    _, rotation, _ = matrix_to_trs(world, name=prim.GetPath().pathString)
    if policy == "orient":
        scene.render["environment_rotation"] = rotation
    elif policy != "unoriented":
        raise ConversionError(f"unknown dome policy '{policy}'")
    specs = dome.GetTextureFileAttr().GetPropertyStack()
    if not specs:
        raise ConversionError(f"{prim.GetPath()}: cannot resolve dome texture {texture.path}")
    path = texture.resolvedPath or Sdf.ComputeAssetPathRelativeToLayer(specs[0].layer, texture.path)
    scene.render["environment_map"] = path
    intensity = float(dome.GetIntensityAttr().Get() or 0.0)
    exposure = float(dome.GetExposureAttr().Get() or 0.0)
    scene.render["environment_unit_nits"] = intensity * math.pow(2.0, exposure)


def import_usd(
    source: Path,
    *,
    camera: str | None = None,
    width: int = 1920,
    height: int = 1080,
    gate_width_mm: float | None = None,
    ev100: float = 0.0,
    exposure_compensation_ev: float | None = None,
    uv_set: str = "st",
    allow_unrefined: bool = False,
    refine: bool = False,
    arnold_visibility: bool = False,
    flatten_world: bool = False,
    matte_policy: str = "preserve",
    dome_policy: str = "orient",
    include_materials: bool = True,
    duplicate_inputs: str = "first",
    render: dict[str, object] | None = None,
    tonemap: dict[str, object] | None = None,
) -> UsdImport:
    source = Path(source)
    stage = Usd.Stage.Open(str(source))
    if stage is None:
        raise ConversionError(f"cannot open USD stage {source}")
    up_axis = str(UsdGeom.GetStageUpAxis(stage))
    if up_axis != "Y":
        raise ConversionError(f"stage up axis '{up_axis}' is not yet supported; expected Y")
    meters_per_unit = float(UsdGeom.GetStageMetersPerUnit(stage))
    if not math.isfinite(meters_per_unit) or meters_per_unit <= 0.0:
        raise ConversionError("stage metersPerUnit must be finite and positive")
    time = Usd.TimeCode.Default()
    cache = UsdGeom.XformCache(time)
    scene = Scene(source=source, generator="usd_to_aether/1", flattened_world=flatten_world,
                  render=dict(render or {}), tonemap=dict(tonemap or {}))
    used_nodes: set[str] = set()
    used_meshes: set[str] = set()
    names: dict[str, str] = {}
    aether_world: dict[str, tuple] = {}

    for prim in stage.Traverse():
        if prim.IsInstanceable():
            raise ConversionError(
                f"{prim.GetPath()}: instanceable USD prims need explicit instance-proxy expansion"
            )
        if prim.IsA(UsdGeom.Gprim) and not prim.IsA(UsdGeom.Mesh) and not _hidden(prim, time, arnold_visibility):
            raise ConversionError(
                f"{prim.GetPath()}: visible non-mesh Gprim {prim.GetTypeName()} is not converted"
            )
        if not prim.IsA(UsdGeom.Xformable):
            continue
        if flatten_world and not prim.IsA(UsdGeom.Mesh):
            continue
        if prim.IsA(UsdGeom.Mesh) and _hidden(prim, time, arnold_visibility):
            continue
        matte = prim.IsA(UsdGeom.Mesh) and bool(prim.GetAttribute("primvars:isMatteObject").Get())
        if matte and matte_policy == "omit":
            continue
        if matte_policy not in {"preserve", "omit"}:
            raise ConversionError(f"unknown matte policy '{matte_policy}'")
        path = prim.GetPath().pathString
        node_name = unique_name(prim.GetName(), used_nodes)
        names[path] = node_name
        if flatten_world:
            node = Node(node_name)
        else:
            parent_prim = prim.GetParent()
            while parent_prim and parent_prim.GetPath().pathString not in names and not parent_prim.IsPseudoRoot():
                parent_prim = parent_prim.GetParent()
            parent_path = parent_prim.GetPath().pathString if parent_prim else "/"
            xform = UsdGeom.Xformable(prim)
            if parent_path in names:
                local = xform.GetLocalTransformation(time)
                parent = names[parent_path]
            else:
                local = cache.GetLocalToWorldTransform(prim)
                parent = ""
            translate, rotate, scale = matrix_to_trs(
                local, meters_per_unit=meters_per_unit, name=path,
            )
            node = Node(node_name, parent=parent, translate=translate, rotate=rotate, scale=scale)
            parent_trs = aether_world.get(
                parent_path, ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0))
            )
            aether_world[path] = compose_trs(parent_trs, node.translate, node.rotate, node.scale)
        if prim.IsA(UsdGeom.Mesh):
            mesh_name = unique_name(prim.GetName(), used_meshes)
            mesh, material, groups = read_mesh(
                UsdGeom.Mesh(prim), name=mesh_name,
                meters_per_unit=1.0 if flatten_world else meters_per_unit,
                uv_set=uv_set, allow_unrefined=allow_unrefined, refine=refine,
            )
            if flatten_world:
                bake_world_transform(mesh, cache.GetLocalToWorldTransform(prim), meters_per_unit)
            else:
                # Compare Aether's actual hierarchy rule, not just whether the source world matrix
                # happens to be decomposable as some unrelated TRS.
                assert_same_matrix(
                    matrix_to_aether(cache.GetLocalToWorldTransform(prim), meters_per_unit),
                    aether_world[path], path,
                )
            scene.meshes.append(mesh)
            node.mesh = mesh_name
            node.material = material
            node.materials = groups
        node.matte = matte
        scene.nodes.append(node)

    scene.camera = _camera(stage, cache, camera, meters_per_unit, width, height,
                           gate_width_mm, ev100, exposure_compensation_ev)
    for prim in stage.Traverse():
        if not prim.HasAPI(UsdLux.LightAPI):
            continue
        if _hidden(prim, time, arnold_visibility):
            continue
        if prim.IsA(UsdLux.DomeLight):
            _import_dome(scene, prim, cache, dome_policy)
            continue
        light = _light(stage, prim, cache, meters_per_unit)
        if light is not None:
            scene.lights.append(light)
    scene.material_libraries = []
    return UsdImport(
        scene,
        composed_material_documents(stage, duplicate_inputs) if include_materials else [],
        stage,
    )
