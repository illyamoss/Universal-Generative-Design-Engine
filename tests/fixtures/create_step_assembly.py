"""Generate independent nested/repeated STEP occurrences in the native OCC environment."""

import math
import sys
from pathlib import Path

from OCC.Core.BRep import BRep_Builder
from OCC.Core.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCC.Core.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCC.Core.gp import gp_Ax1, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec
from OCC.Core.IFSelect import IFSelect_RetDone
from OCC.Core.Interface import Interface_Static
from OCC.Core.STEPCAFControl import STEPCAFControl_Writer
from OCC.Core.STEPControl import STEPControl_AsIs
from OCC.Core.TCollection import TCollection_ExtendedString
from OCC.Core.TDataStd import TDataStd_Name
from OCC.Core.TDocStd import TDocStd_Document
from OCC.Core.TopLoc import TopLoc_Location
from OCC.Core.TopoDS import TopoDS_Compound
from OCC.Core.XCAFDoc import XCAFDoc_DocumentTool

output, unit = Path(sys.argv[1]), sys.argv[2]
variant = sys.argv[3] if len(sys.argv) > 3 else "default"
document = TDocStd_Document(TCollection_ExtendedString("Fixture"))
XCAFDoc_DocumentTool.SetLengthUnit(document, 0.001)
tool = XCAFDoc_DocumentTool.ShapeTool(document.Main())


def named(label: object, name: str) -> object:
    TDataStd_Name.Set(label, TCollection_ExtendedString(name))
    return label


def assembly(name: str) -> object:
    compound = TopoDS_Compound()
    BRep_Builder().MakeCompound(compound)
    label = tool.NewShape()
    tool.SetShape(label, compound)
    return named(label, name)


root = assembly("Fixture assembly")
sub = assembly("Subassembly")
part = named(tool.AddShape(BRepPrimAPI_MakeBox(10, 4, 2).Shape(), False), "Block é")
inner = gp_Trsf()
inner.SetTranslation(gp_Vec(3, 0, 0))
named(tool.AddComponent(sub, part, TopLoc_Location(inner)), "Inset block")
rotated = gp_Trsf()
rotated.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(0, 0, 1)), math.pi / 2)
rotated.SetTranslationPart(gp_Vec(20, 0, 0))
named(tool.AddComponent(root, sub, TopLoc_Location(rotated)), "Rotated group")
shifted = gp_Trsf()
shifted.SetTranslation(gp_Vec(40000 if variant == "oversize" else 40, 0, 0))
named(tool.AddComponent(root, part, TopLoc_Location(shifted)), "Right block")
if variant == "surface":
    tool.AddShape(BRepBuilderAPI_MakeFace(gp_Pln(), 0, 1, 0, 1).Face(), False)
if variant == "multiple_roots":
    named(tool.AddShape(BRepPrimAPI_MakeBox(1, 1, 1).Shape(), False), "Extra root")
tool.UpdateAssemblies()
writer = STEPCAFControl_Writer()
writer.SetNameMode(True)
Interface_Static.SetCVal("write.step.unit", unit)
multi = str(output.parent / "external_") if variant == "external" else None
if multi is None:
    assert writer.Transfer(document, STEPControl_AsIs)
else:
    assert writer.Transfer(document, STEPControl_AsIs, multi)
assert writer.Write(str(output)) == IFSelect_RetDone
