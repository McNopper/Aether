"""OpenUSD mesh topology/primvars/material subsets to the shared Aether IR."""

from __future__ import annotations

import math

from pxr import Gf, UsdGeom, UsdShade

from scene_to_aether import ConversionError, Face, Mesh
from scene_to_aether.geometry import generate_normals
from scene_to_aether.subdivision import subdivide_mesh


def _bound_material(prim) -> str:
    material, _ = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
    return material.GetPrim().GetName() if material else ""


def _indices(primvar) -> list[int]:
    return [int(value) for value in primvar.GetIndices()]


def _carrying(primvar):
    """`primvar` if it has a valid attribute with values, else None.

    The truth value of a primvar object is not a validity test: a valid UsdGeom.Primvar that holds
    values can be falsy, so `... if primvar else []` silently drops what was read.
    """

    if primvar is None:
        return None
    attribute = primvar.GetAttr()
    if not attribute or not attribute.IsValid() or not primvar.Get():
        return None
    return primvar


def _authored_normals(mesh: UsdGeom.Mesh):
    """The shading normals a USD mesh authors, as a primvar, or None.

    USD keeps them in the mesh's builtin `normals` attribute (interpolation in
    `normalsInterpolation`, indices in `primvars:normals:indices`). PrimvarsAPI.GetPrimvar("normals")
    does not return that attribute - the name resolves to a `primvars:normals` property only - so the
    builtin attribute is wrapped directly. Looking the normals up through the API dropped every
    authored normal of every mesh and replaced it with a geometric one.
    """

    attribute = mesh.GetNormalsAttr()
    if not attribute or not attribute.IsValid():
        return None
    return _carrying(UsdGeom.Primvar(attribute))


def _domain_index(primvar, interpolation: str, face: int, corner: int, vertex: int) -> int:
    if interpolation == "constant":
        return 0
    if interpolation == "uniform":
        return face
    if interpolation in {"vertex", "varying"}:
        return vertex
    if interpolation == "faceVarying":
        return corner
    raise ConversionError(f"{primvar.GetAttr().GetPath()}: unsupported interpolation '{interpolation}'")


def _mapped_index(primvar, domain: int, size: int, indexed: list[int]) -> int:
    index = indexed[domain] if indexed else domain
    if index < 0 or index >= size:
        raise ConversionError(f"{primvar.GetAttr().GetPath()}: primvar index {index} is out of range")
    return index


def read_mesh(
    mesh: UsdGeom.Mesh,
    *,
    name: str,
    meters_per_unit: float = 1.0,
    uv_set: str = "st",
    allow_unrefined: bool = False,
    refine: bool = False,
) -> tuple[Mesh, str, dict[str, str]]:
    """Convert one composed USD mesh without applying its node transform."""

    prim = mesh.GetPrim()
    scheme = str(mesh.GetSubdivisionSchemeAttr().Get() or "none")
    level = prim.GetAttribute("primvars:arnold:subdiv_iterations").Get()
    if scheme != "none" and not allow_unrefined and not refine:
        detail = f" (Arnold level {level})" if level is not None else ""
        raise ConversionError(
            f"{prim.GetPath()}: subdivision scheme '{scheme}'{detail} needs evaluated refinement; "
            "use --refine for the restricted Catmull-Clark evaluator or --allow-unrefined for diagnostics"
        )
    if refine and scheme not in {"none", "catmullClark"}:
        raise ConversionError(f"{prim.GetPath()}: unsupported subdivision scheme '{scheme}'")
    points = mesh.GetPointsAttr().Get()
    counts = [int(v) for v in mesh.GetFaceVertexCountsAttr().Get()]
    indices = [int(v) for v in mesh.GetFaceVertexIndicesAttr().Get()]
    if not points or not counts:
        raise ConversionError(f"{prim.GetPath()}: empty mesh")
    if sum(counts) != len(indices):
        raise ConversionError(f"{prim.GetPath()}: faceVertexCounts/faceVertexIndices size mismatch")
    if any(count < 3 for count in counts):
        raise ConversionError(f"{prim.GetPath()}: polygon with fewer than three corners")

    primvars = UsdGeom.PrimvarsAPI(prim)
    uv = _carrying(primvars.GetPrimvar(uv_set))
    uv_values = list(uv.Get()) if uv is not None else []
    uv_indices = _indices(uv) if uv is not None else []
    uv_interpolation = str(uv.GetInterpolation()) if uv is not None else ""
    normals = _authored_normals(mesh)
    normal_values = list(normals.Get()) if normals is not None else []
    normal_indices = _indices(normals) if normals is not None else []
    normal_interpolation = str(normals.GetInterpolation()) if normals is not None else ""
    left_handed = str(mesh.GetOrientationAttr().Get() or "rightHanded") == "leftHanded"

    whole_material = _bound_material(prim)
    face_materials: dict[int, str] = {}
    face_groups: dict[int, str] = {}
    for subset in UsdGeom.Subset.GetGeomSubsets(mesh):
        subset_prim = subset.GetPrim()
        if str(subset.GetFamilyNameAttr().Get()) != "materialBind":
            continue
        material = _bound_material(subset_prim) or whole_material
        for face in subset.GetIndicesAttr().Get():
            face = int(face)
            if face < 0 or face >= len(counts):
                raise ConversionError(f"{subset_prim.GetPath()}: face index {face} is out of range")
            if face in face_groups:
                raise ConversionError(
                    f"{prim.GetPath()}: materialBind subsets overlap at source face {face}"
                )
            face_groups[face] = subset_prim.GetName()
            face_materials[face] = material

    positions = [(float(p[0]) * meters_per_unit,
                  float(p[1]) * meters_per_unit,
                  float(p[2]) * meters_per_unit) for p in points]
    # USD and Blender use bottom-left UVs; Aether's v=0 is the first image row.
    texcoords = [(float(value[0]), 1.0 - float(value[1])) for value in uv_values]
    normal_data = [(float(value[0]), float(value[1]), float(value[2])) for value in normal_values]
    faces: list[Face] = []
    offset = 0
    for face_index, count in enumerate(counts):
        position_ids = tuple(indices[offset:offset + count])
        texcoord_ids = ()
        if uv is not None:
            texcoord_ids = tuple(
                _mapped_index(uv, _domain_index(uv, uv_interpolation, face_index, offset + corner, vertex),
                              len(texcoords), uv_indices)
                for corner, vertex in enumerate(position_ids)
            )
        normal_ids = ()
        if normals is not None:
            normal_ids = tuple(
                _mapped_index(normals,
                              _domain_index(normals, normal_interpolation, face_index, offset + corner, vertex),
                              len(normal_data), normal_indices)
                for corner, vertex in enumerate(position_ids)
            )
        if left_handed:
            position_ids = tuple(reversed(position_ids))
            texcoord_ids = tuple(reversed(texcoord_ids))
            normal_ids = tuple(reversed(normal_ids))
        faces.append(Face(position_ids, texcoord_ids, normal_ids,
                          face_materials.get(face_index, whole_material),
                          face_groups.get(face_index, "")))
        offset += count

    if not normal_data:
        normal_data = generate_normals(positions, faces)
        faces = [Face(face.positions, face.texcoords, face.positions, face.material, face.group)
                 for face in faces]
    else:
        degenerate = [math.sqrt(sum(v * v for v in normal)) <= 0.0 for normal in normal_data]
        if any(degenerate):
            # A degenerate (zero-length) authored normal is treated exactly like a missing one, the
            # way Aether's ObjImporter treats a corner without a `vn`: that corner takes the
            # area-weighted geometric normal of its position, and every other authored normal is
            # kept. The source renderers ignore such a normal instead of rejecting the primitive.
            generated = generate_normals(positions, faces)
            replacements: dict[tuple[int, int], int] = {}
            replaced = []
            for face in faces:
                normals_for_face = list(face.normals)
                for corner, normal_id in enumerate(face.normals):
                    if degenerate[normal_id]:
                        key = (normal_id, face.positions[corner])
                        if key not in replacements:
                            replacements[key] = len(normal_data)
                            normal_data.append(generated[face.positions[corner]])
                        normals_for_face[corner] = replacements[key]
                replaced.append(face if tuple(normals_for_face) == face.normals else
                                 Face(face.positions, face.texcoords, tuple(normals_for_face), face.material, face.group))
            faces = replaced

    result = Mesh(name=name, positions=positions, faces=faces,
                  texcoords=texcoords, normals=normal_data,
                  source_path=prim.GetPath().pathString)
    if refine and scheme == "catmullClark":
        if level is None:
            raise ConversionError(f"{prim.GetPath()}: Catmull-Clark mesh has no authored refinement level")
        for attribute in ("creaseIndices", "creaseLengths", "creaseSharpnesses",
                          "cornerIndices", "cornerSharpnesses", "holeIndices"):
            if prim.GetAttribute(attribute).Get():
                raise ConversionError(f"{prim.GetPath()}: {attribute} is not supported by the restricted evaluator")
        boundary = str(mesh.GetInterpolateBoundaryAttr().Get() or "edgeAndCorner")
        triangle_rule = str(mesh.GetTriangleSubdivisionRuleAttr().Get() or "catmullClark")
        if boundary != "edgeAndCorner" or triangle_rule != "catmullClark":
            raise ConversionError(
                f"{prim.GetPath()}: unsupported subdivision rules {boundary}/{triangle_rule}"
            )
        subdivide_mesh(result, int(level))
    # usemtl owns a subset binding; this map retains the subset's source name as a fallback too.
    group_materials = {face_groups[index]: material for index, material in face_materials.items()}
    return result, whole_material, group_materials


def bake_world_transform(mesh: Mesh, world: Gf.Matrix4d, meters_per_unit: float) -> None:
    """Bake an exact static world transform into a mesh and reverse mirrored winding."""

    scaled = Gf.Matrix4d(world)
    for row in range(4):
        for column in range(3):
            scaled[row, column] *= meters_per_unit
    normal_matrix = scaled.GetInverse().GetTranspose()
    mesh.positions = [tuple(float(v) for v in scaled.Transform(Gf.Vec3d(point)))
                      for point in mesh.positions]
    transformed_normals = []
    for normal in mesh.normals:
        value = normal_matrix.TransformDir(Gf.Vec3d(normal))
        length = math.sqrt(sum(component * component for component in value))
        if length <= 0.0 or not math.isfinite(length):
            raise ConversionError(f"{mesh.name}: degenerate normal after world transform")
        transformed_normals.append(tuple(float(component / length) for component in value))
    mesh.normals = transformed_normals
    if scaled.GetDeterminant() < 0.0:
        mesh.faces = [Face(tuple(reversed(face.positions)), tuple(reversed(face.texcoords)),
                           tuple(reversed(face.normals)), face.material, face.group)
                      for face in mesh.faces]
