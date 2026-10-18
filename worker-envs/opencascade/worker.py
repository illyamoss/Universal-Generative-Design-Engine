"""Create validated B-Reps and interchange artifacts in the isolated OCC runtime."""

import json
import math
import sys
from pathlib import Path
from typing import Any

import OCC
from OCC.Core.Bnd import Bnd_Box
from OCC.Core.BRep import BRep_Builder
from OCC.Core.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCC.Core.BRepBndLib import brepbndlib
from OCC.Core.BRepBuilderAPI import (
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_Transform,
)
from OCC.Core.BRepCheck import BRepCheck_Analyzer
from OCC.Core.BRepGProp import brepgprop
from OCC.Core.BRepLib import breplib
from OCC.Core.BRepMesh import BRepMesh_IncrementalMesh
from OCC.Core.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCC.Core.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    BRepPrimAPI_MakeRevol,
    BRepPrimAPI_MakeSphere,
)
from OCC.Core.BRepTools import breptools
from OCC.Core.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCC.Core.GProp import GProp_GProps
from OCC.Core.IFSelect import IFSelect_RetDone
from OCC.Core.STEPControl import (
    STEPControl_AsIs,
    STEPControl_Reader,
    STEPControl_Writer,
)
from OCC.Core.StlAPI import StlAPI_Writer
from OCC.Core.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID, TopAbs_VERTEX
from OCC.Core.TopExp import TopExp_Explorer
from OCC.Core.TopoDS import TopoDS_Compound, topods
from OCC.Extend.DataExchange import read_stl_file
from solid_features import (
    FEATURES,
    SelectionFailure,
    feature,
    members,
    reject_self_intersection,
    topology,
)
from step_import import import_step

TOLERANCE = 1e-6
PREVIEW_LINEAR_DEFLECTION_MM = 0.01
PREVIEW_ANGULAR_DEFLECTION_RAD = 0.1


class EmptyResult(ValueError):
    """No volumetric solid exists for the requested operation."""


def solid_count(shape: object) -> int:
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    count = 0
    while explorer.More():
        count += 1
        explorer.Next()
    return count


def has_free_geometry(shape: object) -> bool:
    return any(
        TopExp_Explorer(shape, kind, TopAbs_SOLID).More()
        for kind in (TopAbs_FACE, TopAbs_EDGE, TopAbs_VERTEX)
    )


def read_step(path: str) -> object:
    reader = STEPControl_Reader()
    if reader.ReadFile(path) != IFSelect_RetDone or reader.TransferRoots() == 0:
        raise RuntimeError("OpenCASCADE could not read the managed STEP source")
    shape = reader.OneShape()
    if (
        shape.IsNull()
        or solid_count(shape) == 0
        or has_free_geometry(shape)
        or not BRepCheck_Analyzer(shape).IsValid()
    ):
        raise RuntimeError("Managed STEP source must contain valid volumetric solids only")
    return shape


def boolean_shape(parameters: dict[str, Any]) -> object:
    builders = {
        "union": BRepAlgoAPI_Fuse,
        "difference": BRepAlgoAPI_Cut,
        "intersection": BRepAlgoAPI_Common,
    }
    mode = parameters["mode"]
    if mode not in builders:
        raise ValueError("Boolean mode must be union, difference, or intersection")
    target = read_step(parameters["target_step_path"])
    tool = read_step(parameters["tool_step_path"])
    operation = builders[mode](target, tool)
    if not operation.IsDone():
        raise RuntimeError("OpenCASCADE Boolean operation did not complete")
    shape = operation.Shape()
    if shape.IsNull() or solid_count(shape) == 0:
        raise EmptyResult("Boolean operation produced no volumetric solid; operands are unchanged")
    if has_free_geometry(shape):
        raise ValueError("Boolean result contains unsupported lower-dimensional geometry")
    return shape


def opencascade_version() -> str:
    metadata = next(Path(sys.prefix, "conda-meta").glob("occt-*.json"), None)
    if metadata is None:
        raise RuntimeError("OpenCASCADE package metadata is missing")
    return str(json.loads(metadata.read_text(encoding="utf-8"))["version"])


def measure(shape: object) -> tuple[float, list[list[float]]]:
    if not BRepCheck_Analyzer(shape).IsValid():
        raise RuntimeError("OpenCASCADE returned an invalid B-Rep")
    properties = GProp_GProps()
    brepgprop.VolumeProperties(shape, properties)
    bounds = Bnd_Box()
    brepbndlib.AddOptimal(shape, bounds, False, False)
    values = bounds.Get()
    return properties.Mass(), [list(values[:3]), list(values[3:])]


def profile_face(profile: object, *, radial: bool = False, elevation: float = 0) -> object:
    if (
        not isinstance(profile, list)
        or not 3 <= len(profile) <= 128
        or any(
            not isinstance(vertex, list)
            or len(vertex) != 2
            or any(
                not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not -5000 <= value <= 5000
                for value in vertex
            )
            for vertex in profile
        )
        or len({tuple(vertex) for vertex in profile}) != len(profile)
    ):
        raise ValueError("profile_mm requires 3–128 unique finite vertices in [-5000, 5000]")
    if radial and (
        any(radius < 0 for radius, _ in profile) or not any(radius > 0 for radius, _ in profile)
    ):
        raise ValueError("revolution radii must be nonnegative with at least one positive radius")
    points = [gp_Pnt(x, 0, y) if radial else gp_Pnt(x, y, elevation) for x, y in profile]
    # Ask the native library about coincident endpoints; never let it skip an edge silently.
    if any(
        start.IsEqual(end, TOLERANCE)
        for start, end in zip(points, points[1:] + points[:1], strict=True)
    ):
        raise ValueError("profile edge endpoints must be separated by more than 1e-6 mm")
    polygon = BRepBuilderAPI_MakePolygon()
    polygon.Add(points[0])
    for point in points[1:]:
        polygon.Add(point)
        if not polygon.Added():
            raise ValueError("OpenCASCADE rejected a profile vertex")
    polygon.Close()
    if not polygon.IsDone() or not polygon.Wire().Closed():
        raise ValueError("OpenCASCADE could not close the profile")
    face_builder = BRepBuilderAPI_MakeFace(polygon.Wire(), True)
    if not face_builder.IsDone() or not BRepCheck_Analyzer(face_builder.Face()).IsValid():
        raise ValueError("profile must be a simple, non-degenerate closed outline")
    return face_builder.Face()


def extrude_profile(parameters: dict[str, Any]) -> object:
    height = parameters["height_mm"]
    if not isinstance(height, (int, float)) or not math.isfinite(height) or not 0 < height <= 10000:
        raise ValueError("height_mm must be finite and in (0, 10000]")
    prism = BRepPrimAPI_MakePrism(profile_face(parameters["profile_mm"]), gp_Vec(0, 0, height))
    if not prism.IsDone():
        raise ValueError("OpenCASCADE could not extrude the profile")
    solid = prism.Shape()
    if solid.ShapeType() != TopAbs_SOLID or not BRepCheck_Analyzer(solid).IsValid():
        raise ValueError("profile extrusion did not produce a valid solid")
    return solid


def revolve_profile(parameters: dict[str, Any]) -> object:
    angle = parameters["angle_deg"]
    if not isinstance(angle, (int, float)) or not math.isfinite(angle) or not 0 < angle <= 360:
        raise ValueError("angle_deg must be finite and in (0, 360]")
    face = profile_face(parameters["profile_mm"], radial=True)
    revolution = BRepPrimAPI_MakeRevol(
        face, gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), math.radians(angle), True
    )
    if not revolution.IsDone():
        raise ValueError("OpenCASCADE could not revolve the profile")
    solid = revolution.Shape()
    if solid.ShapeType() != TopAbs_SOLID or not BRepCheck_Analyzer(solid).IsValid():
        raise ValueError("profile revolution did not produce a valid solid")
    return solid


def loft_profiles(parameters: dict[str, Any]) -> object:
    sections, mode = parameters["sections_mm"], parameters["mode"]
    if (
        not isinstance(sections, list)
        or not 2 <= len(sections) <= 16
        or mode not in {"ruled", "smooth"}
    ):
        raise ValueError("loft requires 2–16 sections and mode ruled or smooth")
    loft = BRepOffsetAPI_ThruSections(True, mode == "ruled", TOLERANCE)
    loft.CheckCompatibility(True)
    previous_z = None
    vertex_count = None
    for section in sections:
        if not isinstance(section, dict) or set(section) != {"z", "profile"}:
            raise ValueError("loft sections require z and profile")
        z, profile = section["z"], section["profile"]
        if (
            not isinstance(z, (int, float))
            or not math.isfinite(z)
            or abs(z) > 5000
            or (previous_z is not None and z - previous_z <= TOLERANCE)
            or not isinstance(profile, list)
            or not 3 <= len(profile) <= 64
            or (vertex_count is not None and len(profile) != vertex_count)
        ):
            raise ValueError("loft requires compatible profiles with increasing finite section Z")
        face = profile_face(profile, elevation=z)
        loft.AddWire(breptools.OuterWire(face))
        previous_z, vertex_count = z, len(profile)
    loft.Build()
    if not loft.IsDone():
        raise ValueError("OpenCASCADE could not loft the profiles")
    solid = loft.Shape()
    if solid.ShapeType() != TopAbs_SOLID or not BRepCheck_Analyzer(solid).IsValid():
        raise ValueError("profile loft did not produce a valid solid")
    return solid


def main() -> None:
    request: dict[str, Any] = json.load(sys.stdin)
    primitive, parameters = request["primitive"], request["parameters"]
    import_metadata: dict[str, Any] = {}
    if primitive == "cad_mesh_to_step":
        source_stl = Path(parameters["source_stl_path"])
        if not source_stl.is_file() or source_stl.stat().st_size == 0:
            raise ValueError("Mesh-to-STEP conversion requires a nonempty managed STL source")
        sewed = read_stl_file(str(source_stl), sew_shape=True, make_solid=False)
        shells = members(sewed, TopAbs_SHELL)
        if sewed.IsNull() or not 1 <= len(shells) <= 128:
            raise ValueError(
                "OpenCASCADE could not sew the optimized surface into valid closed solids"
            )
        solids = []
        for shell in shells:
            if not shell.Closed():
                raise ValueError("Optimized surface contains an open shell")
            solid_builder = BRepBuilderAPI_MakeSolid(topods.Shell(shell))
            if not solid_builder.IsDone():
                raise ValueError("OpenCASCADE could not convert a closed shell into a solid")
            solid = solid_builder.Solid()
            if not breplib.OrientClosedSolid(solid):
                raise ValueError("OpenCASCADE could not orient a closed optimized shell")
            solids.append(solid)
        if len(solids) == 1:
            shape = solids[0]
        else:
            shape = TopoDS_Compound()
            compound_builder = BRep_Builder()
            compound_builder.MakeCompound(shape)
            for solid in solids:
                compound_builder.Add(shape, solid)
        if has_free_geometry(shape) or not BRepCheck_Analyzer(shape).IsValid():
            raise ValueError("Optimized surface did not produce valid closed solids")
        for solid in members(shape, TopAbs_SOLID):
            solid_volume = measure(solid)[0]
            if (
                not BRepCheck_Analyzer(solid).IsValid()
                or not math.isfinite(solid_volume)
                or solid_volume <= 0
            ):
                raise ValueError("Optimized surface contains an invalid or zero-volume solid")
    elif primitive == "cad_import":
        shape, import_metadata = import_step(parameters)
        if not 1 <= solid_count(shape) <= 128 or has_free_geometry(shape):
            raise ValueError(
                "STEP import requires at most 128 solids and no free surfaces, edges or points"
            )
        for solid in members(shape, TopAbs_SOLID):
            if not BRepCheck_Analyzer(solid).IsValid():
                raise ValueError("STEP import contains an invalid solid")
            solid_volume = measure(solid)[0]
            if not math.isfinite(solid_volume) or solid_volume <= 0:
                raise ValueError("STEP import requires valid positive-volume solids")
    elif primitive == "cad_transform_matrix":
        source = read_step(parameters["source_step_path"])
        matrix = parameters["matrix"]
        transform = gp_Trsf()
        transform.SetValues(*[float(value) for row in matrix for value in row])
        shape = BRepBuilderAPI_Transform(source, transform, True).Shape()
    elif primitive == "cad_tessellate":
        shape = read_step(parameters["source_step_path"])
    elif primitive in FEATURES:
        source = (
            read_step(parameters["source_step_path"]) if "source_step_path" in parameters else None
        )
        try:
            shape = feature(primitive, parameters, source, profile_face)
        except RuntimeError as exc:
            raise ValueError(f"OpenCASCADE rejected the feature: {exc}") from exc
        if shape.IsNull() or solid_count(shape) == 0:
            raise EmptyResult("Feature produced no volumetric solid")
        if solid_count(shape) > 128:
            raise ValueError("Feature exceeds the 128-solid budget")
        if (
            primitive
            in {
                "cad_cone",
                "cad_torus",
                "cad_sweep",
                "cad_fillet",
                "cad_chamfer",
                "cad_shell",
                "cad_offset",
                "cad_sew",
            }
            and solid_count(shape) != 1
        ):
            raise ValueError("Feature requires exactly one resulting solid")
        if has_free_geometry(shape) or not BRepCheck_Analyzer(shape).IsValid():
            raise ValueError("Feature did not produce valid closed volumetric geometry")
        if primitive in {"cad_sweep", "cad_fillet", "cad_chamfer", "cad_shell", "cad_offset"}:
            reject_self_intersection(shape)
        if primitive == "cad_sew":
            old_volume, old_bounds = measure(source)
            new_volume, new_bounds = measure(shape)
            if not math.isclose(old_volume, new_volume, abs_tol=TOLERANCE) or any(
                not math.isclose(a, b, abs_tol=TOLERANCE)
                for ap, bp in zip(old_bounds, new_bounds, strict=True)
                for a, b in zip(ap, bp, strict=True)
            ):
                raise ValueError("Sewing changed source measurements")
    elif primitive == "cad_boolean":
        shape = boolean_shape(parameters)
    elif primitive == "cad_translate":
        translation = parameters["translation_mm"]
        if len(translation) != 3 or any(
            not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not -10000 <= value <= 10000
            for value in translation
        ):
            raise ValueError("translation_mm requires three finite components in [-10000, 10000]")
        source = read_step(parameters["source_step_path"])
        transform = gp_Trsf()
        transform.SetTranslation(gp_Vec(*translation))
        moved = BRepBuilderAPI_Transform(source, transform, True)
        if not moved.IsDone():
            raise RuntimeError("OpenCASCADE could not translate the solid")
        shape = moved.Shape()
    elif primitive == "cad_rotate":
        axis, pivot, angle = parameters["axis"], parameters["pivot"], parameters["angle"]
        if (
            len(axis) != 3
            or any(not math.isfinite(value) or abs(value) > 1 for value in axis)
            or max(abs(value) for value in axis) < 1e-6
            or pivot["unit"] != "mm"
            or len(pivot["value"]) != 3
            or any(not math.isfinite(value) or abs(value) > 10000 for value in pivot["value"])
            or angle["unit"] != "deg"
            or not math.isfinite(angle["value"])
            or abs(angle["value"]) > 360
        ):
            raise ValueError("Invalid rotation axis, pivot or angle")
        source = read_step(parameters["source_step_path"])
        transform = gp_Trsf()
        transform.SetRotation(
            gp_Ax1(gp_Pnt(*pivot["value"]), gp_Dir(*axis)), math.radians(angle["value"])
        )
        rotated = BRepBuilderAPI_Transform(source, transform, True)
        if not rotated.IsDone():
            raise RuntimeError("OpenCASCADE could not rotate the solid")
        shape = rotated.Shape()
    elif primitive == "cad_loft":
        shape = loft_profiles(parameters)
    elif primitive == "cad_revolve":
        shape = revolve_profile(parameters)
    elif primitive == "cad_extrude":
        shape = extrude_profile(parameters)
    elif primitive == "cad_box":
        dimensions = parameters["size_mm"]
        if len(dimensions) != 3 or any(
            not isinstance(item, (int, float))
            or not math.isfinite(item)
            or item <= 0
            or item > 10000
            for item in dimensions
        ):
            raise ValueError("size_mm must contain three finite dimensions in (0, 10000]")
        shape = BRepPrimAPI_MakeBox(*dimensions).Shape()
    elif primitive == "cad_sphere":
        radius = parameters["radius_mm"]
        if (
            not isinstance(radius, (int, float))
            or not math.isfinite(radius)
            or not 0 < radius <= 5000
        ):
            raise ValueError("radius_mm must be finite and in (0, 5000]")
        shape = BRepPrimAPI_MakeSphere(radius).Shape()
    elif primitive == "cad_cylinder":
        radius, height = parameters["radius_mm"], parameters["height_mm"]
        if (
            not isinstance(radius, (int, float))
            or not math.isfinite(radius)
            or not 0 < radius <= 5000
            or not isinstance(height, (int, float))
            or not math.isfinite(height)
            or not 0 < height <= 10000
        ):
            raise ValueError("radius_mm and height_mm are outside their valid ranges")
        shape = BRepPrimAPI_MakeCylinder(radius, height).Shape()
    else:
        raise ValueError(f"Unsupported OpenCASCADE primitive: {primitive}")
    step_path, stl_path = Path(request["step_path"]), Path(request["stl_path"])
    volume, bounds = measure(shape)
    count = solid_count(shape)
    if count == 0 or not math.isfinite(volume) or volume <= 0:
        raise RuntimeError("OpenCASCADE returned no valid positive-volume solid")
    if (
        primitive in FEATURES
        or primitive
        in {"cad_translate", "cad_rotate", "cad_loft", "cad_import", "cad_transform_matrix"}
    ) and any(
        not math.isfinite(value) or abs(value) > 10000 + TOLERANCE
        for point in bounds
        for value in point
    ):
        raise ValueError("Geometry must remain within [-10000, 10000] mm")

    writer = STEPControl_Writer()
    writer.Transfer(shape, STEPControl_AsIs)
    if writer.Write(str(step_path)) != IFSelect_RetDone or step_path.stat().st_size == 0:
        raise RuntimeError("OpenCASCADE failed to write STEP")
    reader = STEPControl_Reader()
    if reader.ReadFile(str(step_path)) != IFSelect_RetDone or reader.TransferRoots() == 0:
        raise RuntimeError("OpenCASCADE failed to reload STEP")
    reloaded_volume, reloaded_bounds = measure(reader.OneShape())
    if (
        solid_count(reader.OneShape()) != count
        or has_free_geometry(reader.OneShape())
        or not math.isclose(reloaded_volume, volume, abs_tol=TOLERANCE)
        or any(
            not math.isclose(actual, expected, abs_tol=TOLERANCE)
            for actual_pair, expected_pair in zip(reloaded_bounds, bounds, strict=True)
            for actual, expected in zip(actual_pair, expected_pair, strict=True)
        )
    ):
        raise RuntimeError("STEP round-trip changed the solid measurements")

    # Retain the qualified analytic primitive tessellation; generic curved CAD needs finer steps.
    linear_deflection, angular_deflection = (
        (0.1, 0.5)
        if primitive in {"cad_sphere", "cad_cylinder"}
        else (PREVIEW_LINEAR_DEFLECTION_MM, PREVIEW_ANGULAR_DEFLECTION_RAD)
    )
    if primitive == "cad_tessellate":
        linear_deflection = float(parameters["linear_deflection"])
        angular_deflection = float(parameters["angular_deflection"])
    mesher = BRepMesh_IncrementalMesh(shape, linear_deflection, False, angular_deflection, True)
    mesher.Perform()
    if not mesher.IsDone():
        raise RuntimeError("OpenCASCADE failed to mesh B-Rep for preview")
    stl_writer = StlAPI_Writer()
    stl_writer.SetASCIIMode(False)
    if not stl_writer.Write(shape, str(stl_path)) or stl_path.stat().st_size == 0:
        raise RuntimeError("OpenCASCADE failed to write STL preview source")
    if count > 1:
        parts = Path(request["stl_parts_path"])
        parts.mkdir()
        for index, solid in enumerate(members(shape, TopAbs_SOLID)):
            part = parts / f"{index:03d}.stl"
            if (
                not stl_writer.Write(solid, str(part))
                or not part.is_file()
                or part.stat().st_size == 0
            ):
                raise RuntimeError("OpenCASCADE failed to write a solid preview part")
    print(
        json.dumps(
            {
                **({"step_import": import_metadata} if import_metadata else {}),
                "volume_mm3": volume,
                "solid_count": count,
                "bounds_mm": bounds,
                "bounds_method": "opencascade_optimal",
                "topology": topology(shape),
                "backend": "opencascade",
                "pythonocc_version": getattr(OCC, "VERSION", "unknown"),
                "opencascade_version": opencascade_version(),
                "tolerance": TOLERANCE,
                "preview_meshing": {
                    "linear_deflection_mm": linear_deflection,
                    "angular_deflection_rad": angular_deflection,
                },
            }
        )
    )


if __name__ == "__main__":
    try:
        main()
    except SelectionFailure as exc:
        print(json.dumps({"error": {"code": exc.code, "message": str(exc)}}))
        raise SystemExit(2) from None
    except EmptyResult as exc:
        print(json.dumps({"error": {"code": "empty_result", "message": str(exc)}}))
        raise SystemExit(2) from None
    except RuntimeError as exc:
        print(json.dumps({"error": {"code": "backend_failure", "message": str(exc)}}))
        raise SystemExit(1) from None
    except ValueError as exc:
        print(json.dumps({"error": {"code": "invalid_input", "message": str(exc)}}))
        raise SystemExit(2) from None
