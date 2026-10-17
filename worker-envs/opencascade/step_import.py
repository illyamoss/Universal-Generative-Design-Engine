"""XDE STEP import: native unit conversion, hierarchy and occurrence placement."""

import math
from typing import Any

from OCC.Core.BRep import BRep_Builder
from OCC.Core.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCC.Core.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf
from OCC.Core.IFSelect import IFSelect_RetDone
from OCC.Core.STEPCAFControl import STEPCAFControl_Reader
from OCC.Core.STEPConstruct import STEPConstruct_ExternRefs
from OCC.Core.TCollection import TCollection_ExtendedString
from OCC.Core.TColStd import TColStd_SequenceOfAsciiString
from OCC.Core.TDataStd import TDataStd_Name
from OCC.Core.TDF import TDF_Label, TDF_LabelSequence
from OCC.Core.TDocStd import TDocStd_Document
from OCC.Core.TopLoc import TopLoc_Location
from OCC.Core.TopoDS import TopoDS_Compound
from OCC.Core.XCAFDoc import XCAFDoc_DocumentTool


def label_name(label: object) -> str | None:
    attribute = label.FindAttribute(TDataStd_Name.GetID(), TDataStd_Name())
    return str(attribute.Get()) if attribute is not None else None


def label_id(label: object) -> str:
    tags = []
    while not label.IsRoot():
        tags.append(str(label.Tag()))
        label = label.Father()
    return ":".join(reversed(tags))


def matrix(location: object) -> list[list[float]]:
    transform = location.Transformation()
    return [[transform.Value(i, j) for j in range(1, 5)] for i in range(1, 4)] + [[0, 0, 0, 1]]


def import_step(parameters: dict[str, Any]) -> tuple[object, dict[str, Any]]:
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    if reader.ReadFile(parameters["source_step_path"]) != IFSelect_RetDone:
        raise ValueError("STEP source could not be parsed")
    basic = reader.ChangeReader()
    if basic.StepModel().NbEntities() > 250_000:
        raise ValueError("STEP source exceeds 250000 entities")
    # Inspect parsed references before Transfer can resolve files outside managed storage.
    external = STEPConstruct_ExternRefs(basic.WS())
    external.LoadExternRefs()
    if external.NbExternRefs():
        raise ValueError(
            "External STEP references are unsupported; upload a self-contained STEP file"
        )
    length, angle, solid_angle = (TColStd_SequenceOfAsciiString() for _ in range(3))
    basic.FileUnits(length, angle, solid_angle)
    if length.Length() == 0:
        raise ValueError("STEP source must declare length units")
    source_units = [length.Value(i).ToCString() for i in range(1, length.Length() + 1)]
    document = TDocStd_Document(TCollection_ExtendedString("UGDE STEP import"))
    XCAFDoc_DocumentTool.SetLengthUnit(document, 0.001)  # XDE internal unit: millimeters.
    basic.SetSystemLengthUnit(1.0)
    if not reader.Transfer(document):
        raise ValueError("OpenCASCADE could not transfer STEP geometry")
    process = basic.WS().TransferReader().TransientProcess()
    failures = process.CheckList(True)
    failures.Start()
    if failures.More():
        raise ValueError("STEP transfer reported failures; partial imports are not accepted")
    checks = process.CheckList(False)
    checks.Start()
    warning_count = 0
    while checks.More():
        warning_count += checks.Value().NbWarnings()
        checks.Next()
    tool = XCAFDoc_DocumentTool.ShapeTool(document.Main())
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    if roots.Length() == 0:
        raise ValueError("STEP source has no geometry roots")
    frame = gp_Trsf()
    if parameters["source_up_axis"] == "Y":
        frame.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(1, 0, 0)), math.pi / 2)
    frame_location = TopLoc_Location(frame)
    selected = parameters.get("component_path")
    builder = BRep_Builder()
    result = TopoDS_Compound()
    builder.MakeCompound(result)
    nodes: list[dict[str, Any]] = []
    found = False

    def visit(label: object, path: list[int], parent: object, ancestors: set[str]) -> None:
        nonlocal found
        if len(path) > 32 or len(nodes) >= 256:
            raise ValueError("STEP hierarchy exceeds 32 levels or 256 occurrences")
        definition = TDF_Label()
        if not tool.GetReferredShape(label, definition):
            definition = label
        identity = label_id(definition)
        if identity in ancestors:
            raise ValueError("STEP hierarchy contains a cyclic assembly reference")
        location = tool.GetLocation(label)
        world = parent.Multiplied(location)
        shape = tool.GetShape(label)
        if shape.IsNull():
            raise ValueError("STEP occurrence has no geometry")
        name = label_name(label)
        definition_name = label_name(definition)
        nodes.append(
            {
                "path": path,
                "name": name or definition_name,
                "definition_name": definition_name,
                "definition_id": identity,
                "is_assembly": tool.IsAssembly(definition),
                "local_transform_mm": matrix(location),
                "world_transform_mm": matrix(frame_location.Multiplied(world)),
            }
        )
        if (selected is None and len(path) == 1) or selected == path:
            placed = shape.Moved(parent)
            placed = BRepBuilderAPI_Transform(placed, frame, True).Shape()
            builder.Add(result, placed)
            found = True
        children = TDF_LabelSequence()
        tool.GetComponents(definition, children)
        for index in range(1, children.Length() + 1):
            visit(children.Value(index), [*path, index - 1], world, ancestors | {identity})

    for index in range(1, roots.Length() + 1):
        visit(roots.Value(index), [index - 1], TopLoc_Location(), set())
    if not found:
        raise ValueError("component_path does not identify an occurrence in this STEP source")
    return result, {
        "source_length_units": source_units,
        "normalized_unit": "mm",
        "source_up_axis": parameters["source_up_axis"],
        "component_path": selected,
        "hierarchy": nodes,
        "root_count": roots.Length(),
        "transfer_warning_count": warning_count,
        "warnings": [
            "Canonical STEP preserves geometry; original source and hierarchy retain assembly metadata. Colors, PMI and material assignments are not interpreted."
        ],
    }
