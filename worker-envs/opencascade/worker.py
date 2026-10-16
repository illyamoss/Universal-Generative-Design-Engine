"""Create validated B-Reps and interchange artifacts in the isolated OCC runtime."""

import json
import math
import sys
from pathlib import Path
from typing import Any

import OCC
from OCC.Core.Bnd import Bnd_Box
from OCC.Core.BRepBndLib import brepbndlib
from OCC.Core.BRepCheck import BRepCheck_Analyzer
from OCC.Core.BRepGProp import brepgprop
from OCC.Core.BRepMesh import BRepMesh_IncrementalMesh
from OCC.Core.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
)
from OCC.Core.GProp import GProp_GProps
from OCC.Core.IFSelect import IFSelect_RetDone
from OCC.Core.STEPControl import (
    STEPControl_AsIs,
    STEPControl_Reader,
    STEPControl_Writer,
)
from OCC.Core.StlAPI import StlAPI_Writer

TOLERANCE = 1e-6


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
    brepbndlib.Add(shape, bounds)
    values = bounds.Get()
    return properties.Mass(), [list(values[:3]), list(values[3:])]


def main() -> None:
    request: dict[str, Any] = json.load(sys.stdin)
    primitive, parameters = request["primitive"], request["parameters"]
    if primitive == "cad_box":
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

    writer = STEPControl_Writer()
    writer.Transfer(shape, STEPControl_AsIs)
    if writer.Write(str(step_path)) != IFSelect_RetDone or step_path.stat().st_size == 0:
        raise RuntimeError("OpenCASCADE failed to write STEP")
    reader = STEPControl_Reader()
    if reader.ReadFile(str(step_path)) != IFSelect_RetDone or reader.TransferRoots() == 0:
        raise RuntimeError("OpenCASCADE failed to reload STEP")
    reloaded_volume, reloaded_bounds = measure(reader.OneShape())
    if not math.isclose(reloaded_volume, volume, abs_tol=TOLERANCE) or any(
        not math.isclose(actual, expected, abs_tol=TOLERANCE)
        for actual_pair, expected_pair in zip(reloaded_bounds, bounds, strict=True)
        for actual, expected in zip(actual_pair, expected_pair, strict=True)
    ):
        raise RuntimeError("STEP round-trip changed the solid measurements")

    mesher = BRepMesh_IncrementalMesh(shape, 0.1, False, 0.5, True)
    mesher.Perform()
    if not mesher.IsDone():
        raise RuntimeError("OpenCASCADE failed to mesh B-Rep for preview")
    stl_writer = StlAPI_Writer()
    stl_writer.SetASCIIMode(False)
    if not stl_writer.Write(shape, str(stl_path)) or stl_path.stat().st_size == 0:
        raise RuntimeError("OpenCASCADE failed to write STL preview source")
    print(
        json.dumps(
            {
                "volume_mm3": volume,
                "bounds_mm": bounds,
                "backend": "opencascade",
                "pythonocc_version": getattr(OCC, "VERSION", "unknown"),
                "opencascade_version": opencascade_version(),
                "tolerance": TOLERANCE,
            }
        )
    )


if __name__ == "__main__":
    main()
