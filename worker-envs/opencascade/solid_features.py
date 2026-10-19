"""Thin native solid-feature calls; no handles leave the OCC worker."""

import math
from itertools import pairwise

from OCC.Core.Bnd import Bnd_Box
from OCC.Core.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCC.Core.BRep import BRep_Builder
from OCC.Core.BRepAdaptor import BRepAdaptor_Curve
from OCC.Core.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Splitter
from OCC.Core.BRepBndLib import brepbndlib
from OCC.Core.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_RightCorner,
    BRepBuilderAPI_RoundCorner,
    BRepBuilderAPI_Sewing,
    BRepBuilderAPI_Transform,
)
from OCC.Core.BRepCheck import BRepCheck_Analyzer
from OCC.Core.BRepExtrema import BRepExtrema_DistShapeShape
from OCC.Core.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
from OCC.Core.BRepGProp import brepgprop
from OCC.Core.BRepLib import breplib
from OCC.Core.BRepOffset import BRepOffset_Skin
from OCC.Core.BRepOffsetAPI import (
    BRepOffsetAPI_MakeOffsetShape,
    BRepOffsetAPI_MakePipeShell,
    BRepOffsetAPI_MakeThickSolid,
)
from OCC.Core.BRepPrimAPI import (
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeHalfSpace,
    BRepPrimAPI_MakeTorus,
)
from OCC.Core.BRepTools import breptools
from OCC.Core.GC import GC_MakeArcOfCircle
from OCC.Core.GeomAbs import GeomAbs_Arc, GeomAbs_Intersection
from OCC.Core.GeomAPI import GeomAPI_Interpolate
from OCC.Core.gp import gp_Ax1, gp_Ax2, gp_Ax3, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec
from OCC.Core.GProp import GProp_GProps
from OCC.Core.TColgp import TColgp_HArray1OfPnt
from OCC.Core.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
from OCC.Core.TopExp import topexp
from OCC.Core.TopoDS import TopoDS_Compound, topods
from OCC.Core.TopTools import TopTools_IndexedMapOfShape, TopTools_ListOfShape

TOLERANCE = 1e-6
FEATURES = {
    "cad_cone",
    "cad_torus",
    "cad_sweep",
    "cad_fillet",
    "cad_chamfer",
    "cad_shell",
    "cad_offset",
    "cad_linear_array",
    "cad_circular_array",
    "cad_mirror",
    "cad_split",
    "cad_trim",
    "cad_sew",
}


class SelectionFailure(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def members(shape, kind):
    mapping = TopTools_IndexedMapOfShape()
    topexp.MapShapes(shape, kind, mapping)
    return [mapping.FindKey(i) for i in range(1, mapping.Extent() + 1)]


def topology(shape):
    result = {}
    for name, kind in (("edges", TopAbs_EDGE), ("faces", TopAbs_FACE)):
        shapes = members(shape, kind)
        entries = []
        for item in shapes[:128]:
            properties = GProp_GProps()
            if kind == TopAbs_EDGE:
                brepgprop.LinearProperties(item, properties)
                measure_name = "length_mm"
            else:
                brepgprop.SurfaceProperties(item, properties)
                measure_name = "area_mm2"
            bounds = Bnd_Box()
            brepbndlib.AddOptimal(item, bounds, False, False)
            coordinates = bounds.Get()
            entries.append(
                {
                    "center_mm": list(properties.CentreOfMass().Coord()),
                    measure_name: properties.Mass(),
                    "bounds_mm": [list(coordinates[:3]), list(coordinates[3:])],
                }
            )
        result[name] = {"count": len(shapes), "truncated": len(shapes) > 128, "items": entries}
    return result


def reject_self_intersection(shape):
    analyzer = BOPAlgo_ArgumentAnalyzer()
    analyzer.SetShape1(shape)
    analyzer.SetSelfInterMode(True)
    analyzer.Perform()
    if analyzer.HasFaulty():
        raise ValueError("Native argument analysis found self-interference in the feature")


def selected(shape, kind, queries):
    candidates = members(shape, kind)
    result = []
    for query in queries:
        matches = []
        for candidate in candidates:
            properties = GProp_GProps()
            if kind == TopAbs_EDGE:
                brepgprop.LinearProperties(candidate, properties)
            else:
                brepgprop.SurfaceProperties(candidate, properties)
            center = query.get("center")
            if (
                center is None
                or properties.CentreOfMass().Distance(gp_Pnt(*center)) <= query["tolerance"]
            ):
                matches.append(candidate)
        if not matches:
            raise SelectionFailure("selection_not_found", "Geometric selection matched no features")
        if len(matches) != query["expected_count"] or any(
            candidate.IsSame(existing) for candidate in matches for existing in result
        ):
            raise SelectionFailure(
                "selection_ambiguous",
                "Geometric selection match count differs or selectors overlap",
            )
        result.extend(matches)
    return result


def shape_list(shapes):
    result = TopTools_ListOfShape()
    for shape in shapes:
        result.Append(shape)
    return result


def built(builder, description):
    builder.Build()
    if not builder.IsDone():
        raise ValueError(
            f"OpenCASCADE could not construct {description} with the supplied parameters"
        )
    result = builder.Shape()
    if result.IsNull() or not BRepCheck_Analyzer(result).IsValid():
        raise ValueError(f"OpenCASCADE returned invalid {description}")
    return result


def closed_solid(shape):
    if shape.ShapeType() == TopAbs_SOLID:
        return shape
    shells = members(shape, TopAbs_SHELL)
    if len(shells) != 1 or not shells[0].Closed():
        raise ValueError("Feature must produce exactly one closed shell")
    builder = BRepBuilderAPI_MakeSolid(topods.Shell(shells[0]))
    if not builder.IsDone():
        raise ValueError("OpenCASCADE could not close the feature as a solid")
    solid = builder.Solid()
    if not breplib.OrientClosedSolid(solid) or not BRepCheck_Analyzer(solid).IsValid():
        raise ValueError("Feature must produce a valid orientable solid")
    return solid


def sweep(parameters, profile_face):
    points = [gp_Pnt(*point) for point in parameters["path"]]
    if any(a.Distance(b) <= TOLERANCE for a, b in pairwise(points)):
        raise ValueError("Sweep path has coincident adjacent points")
    if parameters["curve"] == "polyline":
        polygon = BRepBuilderAPI_MakePolygon()
        polygon.Add(points[0])
        for point in points[1:]:
            polygon.Add(point)
            if not polygon.Added():
                raise ValueError("OpenCASCADE rejected a path vertex")
        if not polygon.IsDone():
            raise ValueError("OpenCASCADE could not build sweep path")
        spine = polygon.Wire()
        first_edge = topods.Edge(members(spine, TopAbs_EDGE)[0])
    elif parameters["curve"] == "arc":
        if len(points) != 3:
            raise ValueError("An arc path requires exactly three points")
        arc = GC_MakeArcOfCircle(*points)
        if not arc.IsDone():
            raise ValueError("OpenCASCADE could not construct the arc path")
        first_edge = BRepBuilderAPI_MakeEdge(arc.Value()).Edge()
        spine = BRepBuilderAPI_MakeWire(first_edge).Wire()
    else:
        data = TColgp_HArray1OfPnt(1, len(points))
        for i, point in enumerate(points, 1):
            data.SetValue(i, point)
        interpolator = GeomAPI_Interpolate(data, False, TOLERANCE)
        interpolator.Perform()
        if not interpolator.IsDone():
            raise ValueError("OpenCASCADE could not interpolate sweep path")
        first_edge = BRepBuilderAPI_MakeEdge(interpolator.Curve()).Edge()
        spine = BRepBuilderAPI_MakeWire(first_edge).Wire()
    curve = BRepAdaptor_Curve(first_edge)
    tangent = gp_Vec()
    location = gp_Pnt()
    curve.D1(curve.FirstParameter(), location, tangent)
    normal, x_direction = gp_Dir(tangent), gp_Dir(*parameters["profile_x"])
    if abs(normal.Dot(x_direction)) > TOLERANCE:
        raise ValueError("profile_x must be perpendicular to the initial native path tangent")
    frame = gp_Ax2(location, normal, x_direction)
    placement = gp_Trsf()
    placement.SetDisplacement(gp_Ax3(), gp_Ax3(frame))
    if parameters.get("profile_radius") is not None:
        from OCC.Core.gp import gp_Circ

        edge = BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(), parameters["profile_radius"])).Edge()
        wire = BRepBuilderAPI_MakeWire(edge).Wire()
    else:
        wire = breptools.OuterWire(profile_face(parameters["profile"]))
    placed = topods.Wire(BRepBuilderAPI_Transform(wire, placement, True).Shape())
    pipe = BRepOffsetAPI_MakePipeShell(spine)
    pipe.SetMode(parameters["trihedron"] == "frenet")
    pipe.SetTransitionMode(
        BRepBuilderAPI_RightCorner
        if parameters["transition"] == "right"
        else BRepBuilderAPI_RoundCorner
    )
    pipe.Add(placed, False, False)
    pipe.Build()
    if not pipe.IsDone() or not pipe.MakeSolid():
        raise ValueError("OpenCASCADE could not build and cap the sweep")
    return pipe.Shape()


def copies(source, parameters, circular):
    count = parameters["count"]
    if count * len(members(source, TopAbs_SOLID)) > 128:
        raise ValueError("Array exceeds the 128-solid budget")
    shapes = [source]
    for index in range(1, count):
        transform = gp_Trsf()
        if circular:
            transform.SetRotation(
                gp_Ax1(gp_Pnt(*parameters["pivot"]["value"]), gp_Dir(*parameters["axis"])),
                math.radians(index * parameters["step_angle"]["value"]),
            )
        else:
            transform.SetTranslation(gp_Vec(*parameters["step"]["value"]).Multiplied(index))
        copy = BRepBuilderAPI_Transform(source, transform, True).Shape()
        for existing in shapes:
            distance = BRepExtrema_DistShapeShape(existing, copy)
            distance.Perform()
            if not distance.IsDone():
                raise ValueError("OpenCASCADE could not verify array separation")
            if distance.Value() <= TOLERANCE:
                raise ValueError("Array copies must not overlap or touch; change step or count")
        shapes.append(copy)
    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    for shape in shapes:
        builder.Add(compound, shape)
    return compound


def feature(name, parameters, source, profile_face):
    if name == "cad_cone":
        return BRepPrimAPI_MakeCone(
            parameters["bottom_radius"], parameters["top_radius"], parameters["height"]
        ).Shape()
    if name == "cad_torus":
        return BRepPrimAPI_MakeTorus(parameters["major_radius"], parameters["minor_radius"]).Shape()
    if name == "cad_sweep":
        return sweep(parameters, profile_face)
    if (
        name in {"cad_fillet", "cad_chamfer", "cad_shell", "cad_offset", "cad_sew"}
        and len(members(source, TopAbs_SOLID)) != 1
    ):
        raise ValueError("This feature requires exactly one source solid")
    if name in {"cad_fillet", "cad_chamfer"}:
        fillet = name == "cad_fillet"
        builder = BRepFilletAPI_MakeFillet(source) if fillet else BRepFilletAPI_MakeChamfer(source)
        for edge in selected(source, TopAbs_EDGE, parameters["edges"]):
            builder.Add(parameters["radius" if fillet else "distance"], topods.Edge(edge))
        return built(builder, "fillet" if fillet else "chamfer")
    if name in {"cad_shell", "cad_offset"}:
        if name == "cad_shell":
            faces = selected(source, TopAbs_FACE, parameters["faces"])
            builder = BRepOffsetAPI_MakeThickSolid()
            builder.MakeThickSolidByJoin(
                source,
                shape_list(faces),
                parameters["thickness"],
                TOLERANCE,
                BRepOffset_Skin,
                False,
                False,
                GeomAbs_Intersection,
            )
        else:
            builder = BRepOffsetAPI_MakeOffsetShape()
            builder.PerformByJoin(
                source,
                parameters["distance"],
                TOLERANCE,
                BRepOffset_Skin,
                False,
                False,
                GeomAbs_Intersection if parameters["join"] == "intersection" else GeomAbs_Arc,
            )
        if not builder.IsDone():
            raise ValueError("OpenCASCADE could not offset the source with these parameters")
        return closed_solid(builder.Shape())
    if name in {"cad_linear_array", "cad_circular_array"}:
        return copies(source, parameters, name == "cad_circular_array")
    if name == "cad_sew":
        sewing = BRepBuilderAPI_Sewing(TOLERANCE)
        for face in members(source, TopAbs_FACE):
            sewing.Add(face)
        sewing.Perform()
        result = closed_solid(sewing.SewedShape())
        if sewing.NbFreeEdges() != 0 or sewing.NbMultipleEdges() != 0:
            raise ValueError("Sewing must produce a closed manifold shell")
        return result
    plane = parameters["plane"]
    origin, normal = gp_Pnt(*plane["origin"]["value"]), gp_Dir(*plane["normal"])
    if name == "cad_mirror":
        transform = gp_Trsf()
        transform.SetMirror(gp_Ax2(origin, normal))
        return BRepBuilderAPI_Transform(source, transform, True).Shape()
    face = BRepBuilderAPI_MakeFace(gp_Pln(origin, normal)).Face()
    if name == "cad_split":
        splitter = BRepAlgoAPI_Splitter()
        splitter.SetArguments(shape_list([source]))
        splitter.SetTools(shape_list([face]))
        result = built(splitter, "plane split")
        if len(members(result, TopAbs_SOLID)) <= len(members(source, TopAbs_SOLID)):
            raise ValueError("Plane did not split any source solid")
        return result
    if name == "cad_trim":
        reference = origin.Translated(
            gp_Vec(normal).Multiplied(1 if parameters["side"] == "positive" else -1)
        )
        halfspace = BRepPrimAPI_MakeHalfSpace(face, reference).Solid()
        return built(BRepAlgoAPI_Common(source, halfspace), "plane trim")
    raise ValueError("Unsupported advanced CAD feature")
