"""OpenUSD importer tests; run with Python plus the full OpenUSD installation."""

from __future__ import annotations

import math
import sys
import tempfile
import tomllib
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade

TOOLS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOOLS))

from scene_to_aether import ConversionError, Face, Mesh, Node, Scene, write_scene  # noqa: E402
from usd_to_aether.materials import apply_composed_values, composed_openpbr_values  # noqa: E402
from usd_to_aether.geometry import read_mesh  # noqa: E402
from usd_to_aether.scene import UsdImport, import_usd  # noqa: E402
from usd_to_aether.usd_to_aether import _assign_variants, convert_materials  # noqa: E402
from mtlx_to_aether import mtlx_to_toml as mtlx  # noqa: E402


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def make_stage(path: Path) -> None:
    stage = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(stage, 0.01)
    UsdGeom.Xform.Define(stage, "/World")
    mesh = UsdGeom.Mesh.Define(stage, "/World/mesh")
    mesh.GetPrim().CreateAttribute("primvars:isMatteObject", Sdf.ValueTypeNames.Bool).Set(True)
    mesh.GetPointsAttr().Set([(-50, 0, -50), (50, 0, -50), (50, 0, 50), (-50, 0, 50)])
    mesh.GetFaceVertexCountsAttr().Set([4])
    mesh.GetFaceVertexIndicesAttr().Set([0, 1, 2, 3])
    mesh.GetSubdivisionSchemeAttr().Set(UsdGeom.Tokens.none)
    uv = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar(
        "st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.faceVarying
    )
    uv.Set([(0, 0), (1, 0), (1, 1), (0, 1)])
    uv.SetIndices([0, 1, 2, 3])

    material = UsdShade.Material.Define(stage, "/World/Looks/test")
    shader = UsdShade.Shader.Define(stage, "/World/Looks/test/surface")
    shader.CreateIdAttr("ND_open_pbr_surface_surfaceshader")
    shader.CreateInput("geometry_thin_walled", Sdf.ValueTypeNames.Bool).Set(True)
    shader.CreateInput("subsurface_weight", Sdf.ValueTypeNames.Float).Set(0.2)
    shader.CreateInput("subsurface_radius", Sdf.ValueTypeNames.Float).Set(0.1)
    # A direct value loses to the composed Material interface input.
    interface = material.CreateInput("specular_ior", Sdf.ValueTypeNames.Float)
    interface.Set(1.5)
    direct_ior = shader.CreateInput("specular_ior", Sdf.ValueTypeNames.Float)
    direct_ior.Set(1.52)
    direct_ior.ConnectToSource(interface)
    constant = UsdShade.Shader.Define(stage, "/World/Looks/test/constant")
    constant.CreateIdAttr("ND_constant_color3")
    constant.CreateInput("value", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0.2, 0.4, 0.6))
    constant_output = constant.CreateOutput("out", Sdf.ValueTypeNames.Color3f)
    base_interface = material.CreateInput("base_color", Sdf.ValueTypeNames.Color3f)
    base_interface.ConnectToSource(constant_output)
    shader.CreateInput("base_color", Sdf.ValueTypeNames.Color3f).ConnectToSource(base_interface)
    shader.CreateInput("transmission_color", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(1.0, 0.0, 0.0))
    nested = UsdShade.NodeGraph.Define(stage, "/World/Looks/test/Nested")
    nested_output = nested.CreateOutput("out", Sdf.ValueTypeNames.Color3f)
    nested_output.ConnectToSource(constant_output)
    shader.CreateInput("emission_color", Sdf.ValueTypeNames.Color3f).ConnectToSource(nested_output)
    shader_output = shader.CreateOutput("surface", Sdf.ValueTypeNames.Token)
    material.CreateOutput("mtlx:surface", Sdf.ValueTypeNames.Token).ConnectToSource(shader_output)
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)
    subset = UsdGeom.Subset.CreateGeomSubset(
        mesh, "material_subset", UsdGeom.Tokens.face, [0], "materialBind"
    )
    UsdShade.MaterialBindingAPI.Apply(subset.GetPrim()).Bind(material)

    camera = UsdGeom.Camera.Define(stage, "/Camera")
    camera.GetFocalLengthAttr().Set(50.0)
    camera.GetHorizontalApertureAttr().Set(36.0)
    camera.GetVerticalApertureAttr().Set(20.25)
    camera.GetFocusDistanceAttr().Set(100.0)
    camera.GetFStopAttr().Set(2.8)
    camera.GetExposureAttr().Set(2.0)
    UsdGeom.Xformable(camera).AddTranslateOp().Set(Gf.Vec3d(0.0, 0.0, 100.0))

    light = UsdLux.RectLight.Define(stage, "/World/panel")
    light.GetIntensityAttr().Set(1500.0)
    light.GetExposureAttr().Set(2.6)
    light.GetWidthAttr().Set(2.0)
    light.GetHeightAttr().Set(2.0)
    light.GetNormalizeAttr().Set(True)
    UsdGeom.Xformable(light).AddScaleOp().Set(Gf.Vec3f(6.1585, 6.1585, 6.1585))
    point = UsdLux.SphereLight.Define(stage, "/World/point")
    point.GetIntensityAttr().Set(400.0)
    point.GetExposureAttr().Set(2.6)
    point.GetNormalizeAttr().Set(True)
    point.GetRadiusAttr().Set(3.0)
    sky_rig = UsdGeom.Xform.Define(stage, "/World/SkyRig")
    UsdGeom.Xformable(sky_rig).AddRotateYOp().Set(90.0)
    dome = UsdLux.DomeLight.Define(stage, "/World/SkyRig/Sky")
    dome.GetTextureFileAttr().Set(Sdf.AssetPath("environment.exr"))
    dome.GetTextureFormatAttr().Set("latlong")
    dome.GetIntensityAttr().Set(1.0)
    stage.GetRootLayer().Save()
    # Original MaterialX source with a deliberate duplicate: policy last selects the graph.
    path.with_name("test.mtlx").write_text(
        '<materialx version="1.39"><open_pbr_surface name="surface" type="surfaceshader">'
        '<input name="transmission_color" type="color3" value="1, 0, 0" />'
        '<input name="transmission_color" type="color3" nodename="constant" />'
        '</open_pbr_surface></materialx>'
    )


def main() -> int:
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        source = root / "fixture.usda"
        make_stage(source)
        imported = import_usd(source, camera="Camera", width=16, height=9,
                              gate_width_mm=36.0, ev100=0.0,
                              render={"reference": "preview"}, tonemap={"reference": "hable"})
        scene = imported.scene
        expect(len(scene.meshes) == 1 and len(scene.meshes[0].positions) == 4, "four direct points")
        expect(scene.meshes[0].positions[0] == (-0.5, 0.0, -0.5), "source cm to metres")
        expect(scene.meshes[0].texcoords[3] == (0.0, 0.0), "USD UV V flip")
        expect(scene.meshes[0].faces[0].material == "test", "subset material name")
        expect(scene.meshes[0].faces[0].group == "material_subset", "subset group")
        expected_fov = math.degrees(2.0 * math.atan(20.25 / 100.0))
        expect(abs(scene.camera.vertical_field_of_view - expected_fov) < 1e-10, "camera FOV")
        expect(abs(scene.camera.translate[2] - 1.0) < 1e-10, "camera translation metres")
        expect(abs(scene.camera.lens_radius - 50.0 / 5.6 / 1000.0) < 1e-9, f"thin lens radius: {scene.camera.lens_radius}")
        expect(abs(scene.camera.focus_distance - 1.0) < 1e-10, "focus distance metres")
        expect(scene.camera.exposure_compensation_ev == 2.0, "composed USD camera exposure")
        overridden = import_usd(source, camera="Camera", exposure_compensation_ev=-1.0)
        expect(overridden.scene.camera.exposure_compensation_ev == -1.0, "explicit exposure override wins")
        expect(len(scene.lights) == 2, "rect and normalized sphere lights")
        panel = next(light for light in scene.lights if light.name == "panel")
        expect(panel.type == "rect", "rect light")
        expected_nit = 1500.0 * 2.0**2.6 * 0.01**2 / ((2.0 * 6.1585 * 0.01)**2)
        expect(math.isclose(panel.intensity, expected_nit, rel_tol=1e-6), f"normalized rect units: {panel.intensity} expected {expected_nit}")
        point = next(light for light in scene.lights if light.name == "point")
        expected_candela = 400.0 * 2.0**2.6 * 0.25 * 0.01**2
        expect(point.unit == "candela" and math.isclose(point.intensity, expected_candela, rel_tol=1e-6),
               f"normalized sphere metres: {point.intensity} expected {expected_candela}")
        rotation = scene.render["environment_rotation"]
        expected_rotation = (0.0, math.sqrt(0.5), 0.0, math.sqrt(0.5))
        alignment = sum(a * b for a, b in zip(rotation, expected_rotation))
        expect(abs(abs(alignment) - 1.0) < 1e-6,
               f"composed parent dome rotation, quaternion sign invariant: {rotation}")
        unoriented = import_usd(source, camera="Camera", dome_policy="unoriented")
        expect("environment_rotation" not in unoriented.scene.render,
               "explicit unoriented dome diagnostic control")
        expect(next(node for node in scene.nodes if node.mesh == "mesh").matte,
               "USD matte is preserved by default")
        omitted = import_usd(source, camera="Camera", matte_policy="omit")
        expect(not omitted.scene.meshes, "explicit matte omission diagnostic")
        flattened_matte = import_usd(source, camera="Camera", flatten_world=True)
        expect(next(node for node in flattened_matte.scene.nodes if node.mesh == "mesh").matte,
               "matte survives exact world flattening")

        values = composed_openpbr_values(imported.stage)
        expect(values["test"]["geometry_thin_walled"].value is True, "direct thin-walled producer")
        expect(values["test"]["specular_ior"].value == 1.5, "interface value wins over direct value")
        references = convert_materials(imported, root)
        expect(references == ["materials/test.materials.toml"], "composed XML material output")
        output = root / "fixture.scene.toml"
        write_scene(scene, output)
        document = tomllib.loads(output.read_text())
        expect(document["mesh"][0]["name"] == "mesh", "scene mesh")
        mesh_node = next(node for node in document["node"] if node.get("mesh") == "mesh")
        expect(mesh_node["material"] == "test", "scene material")
        material_doc = tomllib.loads((root / "materials/test.materials.toml").read_text())
        expect(material_doc["test"]["geometry_thin_walled"] is True, "composed thin-walled TOML")
        expect(abs(material_doc["test"]["subsurface_weight"] - 0.2) < 1e-7, "composed SSS weight")
        # The composed value arrives as float32 (0.1 is 0.10000000149011612), hence the 1e-7 that the
        # neighbouring float32 expectations use as well.
        expect(abs(material_doc["test"]["subsurface_radius"] - 0.1) < 1e-7,
               f"composed radius: OpenPBR centimetres, stored verbatim: {material_doc['test']['subsurface_radius']!r}")
        expect(material_doc["test"]["specular_ior"] == 1.5, "composed interface IOR")
        expect(all(abs(a - b) < 1e-7 for a, b in zip(material_doc["test"]["base_color"], (0.2, 0.4, 0.6))),
               f"Material interface to constant graph: {material_doc['test'].get('base_color')}")
        expect(material_doc["test"]["emission_color"] == material_doc["test"]["base_color"],
               "nested NodeGraph to the same terminal constant")
        expect(material_doc["test"]["transmission_color"] == [1.0, 0.0, 0.0],
               "default composed USD duplicate policy retains the first literal")
        expect(len(imported.documents[0].duplicates) == 1 and
               imported.documents[0].duplicates[0].resolution == "first",
               "default duplicate declaration is reported")
        last = import_usd(source, camera="Camera", duplicate_inputs="last")
        convert_materials(last, root / "last")
        last_doc = tomllib.loads((root / "last/materials/test.materials.toml").read_text())
        expect(last_doc["test"]["transmission_color"] == last_doc["test"]["base_color"],
               "explicit duplicate policy last restores the graph connection")
        expect(last.documents[0].duplicates[0].resolution == "last",
               "explicit last duplicate declaration is reported")
        try:
            import_usd(source, camera="Camera", duplicate_inputs="error")
        except mtlx.MaterialXError as error:
            expect("duplicate input" in str(error), "duplicate-input error policy")
        else:
            raise AssertionError("duplicate-input error policy did not reject the fixture")

        # Negative material control: removing the actual override must not produce a change.
        baseline = mtlx.MaterialLibrary(materials=[mtlx.OpenPBRMaterial(name="test", source_name="test")])
        expect(apply_composed_values(baseline, {}) == {}, "empty override negative control")

        # Full-tile UV boundaries are not crossings; a genuine interior crossing must fail.
        quad = Mesh("quad", [(0.0, 0.0, 0.0)] * 4,
                    [Face((0, 1, 2, 3), (0, 1, 2, 3), material="mat")],
                    texcoords=[(0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)])
        tiled_scene = Scene(meshes=[quad], nodes=[Node("quad", mesh="quad")])
        variants = mtlx.MaterialLibrary(materials=[
            mtlx.OpenPBRMaterial(name=f"mat_{tile}", source_name="mat", tile=tile)
            for tile in (1001, 1002, 1011, 1012)
        ])
        tiled_import = UsdImport(tiled_scene, [], None)
        _assign_variants(tiled_import, [variants])
        expect(quad.faces[0].material == "mat_1001", f"full-tile quad interior: {quad.faces[0].material}")
        quad.texcoords = [(-0.1, 1.0), (0.1, 1.0), (0.1, 0.0), (-0.1, 0.0)]
        quad.faces[0] = Face(quad.faces[0].positions, quad.faces[0].texcoords, material="mat")
        try:
            _assign_variants(tiled_import, [variants])
        except ConversionError as error:
            expect("crosses" in str(error) or "crossing" in str(error), "genuine UDIM crossing control")
        else:
            raise AssertionError("cross-tile polygon was accepted")

        # True shear cannot round-trip as editable TRS, but exact static world baking preserves it.
        stage = Usd.Stage.Open(str(source))
        mesh = UsdGeom.Mesh.Get(stage, "/World/mesh")
        shear = Gf.Matrix4d(1.0, 0.0, 0.0, 0.0,
                            0.0, 1.0, 0.0, 0.0,
                            0.0, 0.25, 1.0, 0.0,
                            0.0, 0.0, 0.0, 1.0)
        UsdGeom.Xformable(mesh).AddTransformOp().Set(shear)
        stage.GetRootLayer().Save()
        try:
            import_usd(source, camera="Camera")
        except ConversionError as error:
            expect("shear" in str(error) or "non-TRS" in str(error), "true shear rejection")
        else:
            raise AssertionError("true shear was silently approximated")
        flattened = import_usd(source, camera="Camera", flatten_world=True)
        baked = next(mesh for mesh in flattened.scene.meshes if mesh.source_path == "/World/mesh")
        expect(abs(baked.positions[0][1] + 0.125) < 1e-9, "flattened shear position")
        baked_face = baked.faces[0]
        p0, p1, p2 = (baked.positions[baked_face.positions[index]] for index in (0, 1, 2))
        tangents = [tuple(p1[axis] - p0[axis] for axis in range(3)),
                    tuple(p2[axis] - p1[axis] for axis in range(3))]
        normal = baked.normals[baked_face.normals[0]]
        tangent_dots = [sum(tangent[axis] * normal[axis] for axis in range(3)) for tangent in tangents]
        expect(max(abs(value) for value in tangent_dots) < 1e-9,
               f"flattened normal remains orthogonal to both tangents: {tangent_dots}")

        stage = Usd.Stage.Open(str(source))
        mesh = UsdGeom.Mesh.Get(stage, "/World/mesh")
        for op in UsdGeom.Xformable(mesh).GetOrderedXformOps():
            op.Set(Gf.Matrix4d(1.0))
        # Locally valid TRS still produces world shear under a rotated child/scaled parent.
        UsdGeom.Xformable.Get(stage, "/World").AddScaleOp().Set(Gf.Vec3f(2.0, 1.0, 1.0))
        UsdGeom.Xformable(mesh).AddRotateZOp().Set(45.0)
        stage.GetRootLayer().Save()
        try:
            import_usd(source, camera="Camera")
        except ConversionError as error:
            expect("shear" in str(error) or "non-TRS" in str(error), "hierarchy-induced shear rejection")
        else:
            raise AssertionError("hierarchy-induced shear was accepted")
        import_usd(source, camera="Camera", flatten_world=True)
        UsdGeom.Xformable.Get(stage, "/World").GetOrderedXformOps()[0].Set(Gf.Vec3f(1.0, 1.0, 1.0))
        for op in UsdGeom.Xformable(mesh).GetOrderedXformOps():
            if "rotateZ" in op.GetName():
                op.Set(0.0)
            else:
                op.Set(Gf.Matrix4d(1.0))
        mesh.GetSubdivisionSchemeAttr().Set(UsdGeom.Tokens.catmullClark)
        mesh.GetPrim().CreateAttribute("primvars:arnold:subdiv_iterations", Sdf.ValueTypeNames.UChar).Set(1)
        stage.GetRootLayer().Save()
        try:
            import_usd(source, camera="Camera")
        except ConversionError as error:
            expect("refinement" in str(error), "subdivision must name the missing refinement")
        else:
            raise AssertionError("subdivided mesh was silently exported as a cage")
        import_usd(source, camera="Camera", allow_unrefined=True)
        refined = import_usd(source, camera="Camera", refine=True)
        refined_mesh = next(mesh for mesh in refined.scene.meshes if mesh.source_path == "/World/mesh")
        expect(len(refined_mesh.positions) == 9 and len(refined_mesh.faces) == 4,
               "USD restricted Catmull-Clark level one")

        # Corrupt one UV index: conversion must fail, not drop the UVs.
        stage = Usd.Stage.Open(str(source))
        UsdGeom.PrimvarsAPI(UsdGeom.Mesh.Get(stage, "/World/mesh")).GetPrimvar("st").SetIndices([0, 1, 2, 99])
        stage.GetRootLayer().Save()
        try:
            import_usd(source, camera="Camera", allow_unrefined=True)
        except ConversionError as error:
            expect("out of range" in str(error), "corrupt UV index diagnostic")
        else:
            raise AssertionError("corrupt UV index was accepted")

        sphere_source = root / "sphere.usda"
        stage = Usd.Stage.CreateNew(str(sphere_source))
        UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
        UsdGeom.Camera.Define(stage, "/Camera")
        UsdGeom.Sphere.Define(stage, "/VisibleSphere")
        stage.GetRootLayer().Save()
        try:
            import_usd(sphere_source)
        except ConversionError as error:
            expect("VisibleSphere" in str(error), "visible non-mesh Gprim is named")
        else:
            raise AssertionError("visible USD sphere silently disappeared")

        shaped_source = root / "shaped.usda"
        make_stage(shaped_source)
        stage = Usd.Stage.Open(str(shaped_source))
        point = UsdLux.SphereLight.Get(stage, "/World/point")
        shaping = UsdLux.ShapingAPI.Apply(point.GetPrim())
        shaping.GetShapingFocusAttr().Set(1.0)
        stage.GetRootLayer().Save()
        try:
            import_usd(shaped_source, camera="Camera")
        except ConversionError as error:
            expect("focus" in str(error), "unsupported shaping focus is named")
        else:
            raise AssertionError("unsupported light-shaping focus was ignored")

    # A degenerate (zero-length) authored normal is replaced per corner, the way Aether's
    # ObjImporter treats a corner without a `vn`; every other authored normal is kept as authored.
    stage = Usd.Stage.CreateInMemory()
    mesh = UsdGeom.Mesh.Define(stage, "/World/degenerate")
    mesh.GetPointsAttr().Set([Gf.Vec3f(0.0, 0.0, 0.0), Gf.Vec3f(1.0, 0.0, 0.0),
                              Gf.Vec3f(1.0, 1.0, 0.0), Gf.Vec3f(0.0, 1.0, 0.0)])
    mesh.GetFaceVertexCountsAttr().Set([4])
    mesh.GetFaceVertexIndicesAttr().Set([0, 1, 2, 3])
    mesh.GetSubdivisionSchemeAttr().Set(UsdGeom.Tokens.none)  # USD's fallback scheme is catmullClark
    mesh.GetNormalsAttr().Set([Gf.Vec3f(0.0, 0.6, 0.8), Gf.Vec3f(0.0, 0.0, 0.0),
                               Gf.Vec3f(0.0, 0.6, 0.8), Gf.Vec3f(0.0, 0.6, 0.8)])
    mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
    converted, _, _ = read_mesh(mesh, name="degenerate")
    authored = (0.0, 0.6, 0.8)  # Gf.Vec3f stores float32, hence the tolerance
    same = lambda a, b: all(abs(x - y) < 1e-6 for x, y in zip(a, b))  # noqa: E731 - local helper
    expect(same(converted.normals[0], authored) and same(converted.normals[2], authored) and same(converted.normals[3], authored),
           f"authored normals survive a degenerate one elsewhere in the mesh: {converted.normals}")
    expect(len(converted.normals) == 5 and same(converted.normals[4], (0.0, 0.0, 1.0)),
           f"the degenerate corner takes the geometric normal of its position: {converted.normals[4:]}")
    expect(tuple(converted.faces[0].normals) == (0, 4, 2, 3),
           f"only the degenerate corner is re-addressed: {converted.faces[0].normals}")
    print("usd_to_aether: 55 checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
