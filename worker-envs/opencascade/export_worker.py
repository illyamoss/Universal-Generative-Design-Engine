"""Write separate named CAD components with XDE and independently reload the STEP."""

import json
import math
import sys

from OCC.Core.BRep import BRep_Builder
from OCC.Core.IFSelect import IFSelect_RetDone
from OCC.Core.STEPCAFControl import STEPCAFControl_Writer
from OCC.Core.STEPControl import STEPControl_AsIs
from OCC.Core.TCollection import TCollection_ExtendedString
from OCC.Core.TDataStd import TDataStd_Name
from OCC.Core.TDocStd import TDocStd_Document
from OCC.Core.TopLoc import TopLoc_Location
from OCC.Core.TopoDS import TopoDS_Compound
from OCC.Core.XCAFDoc import XCAFDoc_DocumentTool
from worker import measure, opencascade_version, read_step, solid_count


def main() -> None:
    request = json.load(sys.stdin)
    document = TDocStd_Document(TCollection_ExtendedString("UGDE engineering export"))
    XCAFDoc_DocumentTool.SetLengthUnit(document, 0.001)
    tool = XCAFDoc_DocumentTool.ShapeTool(document.Main())
    compound = TopoDS_Compound()
    BRep_Builder().MakeCompound(compound)
    root = tool.NewShape()
    tool.SetShape(root, compound)
    TDataStd_Name.Set(root, TCollection_ExtendedString("Design export"))
    volume, count = 0.0, 0
    for source in request["sources"]:
        shape = read_step(source["path"])
        count += solid_count(shape)
        volume += measure(shape)[0]
        if count > 128:
            raise ValueError("STEP export exceeds 128 solids")
        part = tool.AddShape(shape, False)
        TDataStd_Name.Set(
            part, TCollection_ExtendedString(source["object_id"] + ": " + source["label"])
        )
        tool.AddComponent(root, part, TopLoc_Location())
    tool.UpdateAssemblies()
    expected_bounds = measure(tool.GetShape(root))[1]
    writer = STEPCAFControl_Writer()
    writer.SetNameMode(True)
    if (
        not writer.Transfer(document, STEPControl_AsIs)
        or writer.Write(request["output_path"]) != IFSelect_RetDone
    ):
        raise RuntimeError("XDE STEP export failed")
    reloaded = read_step(request["output_path"])
    actual_volume, actual_bounds = measure(reloaded)
    if (
        solid_count(reloaded) != count
        or not math.isclose(actual_volume, volume, abs_tol=1e-6)
        or any(
            not math.isclose(a, b, abs_tol=1e-6)
            for first, second in zip(expected_bounds, actual_bounds, strict=True)
            for a, b in zip(first, second, strict=True)
        )
    ):
        raise RuntimeError("STEP export round-trip changed solid measurements")
    print(
        json.dumps(
            {
                "backend": "opencascade",
                "opencascade_version": opencascade_version(),
                "format": "step",
                "unit": "mm",
                "up_axis": "Z",
                "solid_count": count,
                "volume_mm3": volume,
                "bounds_mm": actual_bounds,
                "components": len(request["sources"]),
            }
        )
    )


if __name__ == "__main__":
    main()
