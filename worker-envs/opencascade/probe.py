"""Qualify the isolated OpenCASCADE runtime with an analytic STEP round-trip."""

import json
import math
import platform
import sys
import tempfile
from pathlib import Path

import OCC
from OCC.Core.Bnd import Bnd_Box
from OCC.Core.BRepBndLib import brepbndlib
from OCC.Core.BRepCheck import BRepCheck_Analyzer
from OCC.Core.BRepGProp import brepgprop
from OCC.Core.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCC.Core.GProp import GProp_GProps
from OCC.Core.IFSelect import IFSelect_RetDone
from OCC.Core.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer

EXPECTED_BOUNDS = (0.0, 0.0, 0.0, 20.0, 10.0, 5.0)
EXPECTED_VOLUME = 1000.0
TOLERANCE = 1e-6


def opencascade_version() -> str:
    metadata = next(Path(sys.prefix, "conda-meta").glob("occt-*.json"), None)
    if metadata is None:
        raise RuntimeError("OpenCASCADE package metadata is missing from this worker")
    return str(json.loads(metadata.read_text(encoding="utf-8"))["version"])


def measure(shape: object) -> tuple[float, tuple[float, ...]]:
    if not BRepCheck_Analyzer(shape).IsValid():
        raise RuntimeError("OpenCASCADE returned an invalid B-Rep")
    properties = GProp_GProps()
    brepgprop.VolumeProperties(shape, properties)
    bounding_box = Bnd_Box()
    brepbndlib.Add(shape, bounding_box)
    return properties.Mass(), bounding_box.Get()


def check_measurements(volume: float, bounds: tuple[float, ...]) -> None:
    if not math.isclose(volume, EXPECTED_VOLUME, abs_tol=TOLERANCE):
        raise AssertionError(f"Expected {EXPECTED_VOLUME} mm³, received {volume} mm³")
    if len(bounds) != len(EXPECTED_BOUNDS) or any(
        not math.isclose(actual, expected, abs_tol=TOLERANCE)
        for actual, expected in zip(bounds, EXPECTED_BOUNDS, strict=True)
    ):
        raise AssertionError(f"Expected bounds {EXPECTED_BOUNDS}, received {bounds}")


def main() -> None:
    shape = BRepPrimAPI_MakeBox(20.0, 10.0, 5.0).Shape()
    volume, bounds = measure(shape)
    check_measurements(volume, bounds)

    with tempfile.TemporaryDirectory(prefix="ugde-occ-") as directory:
        step_path = Path(directory) / "box.step"
        writer = STEPControl_Writer()
        writer.Transfer(shape, STEPControl_AsIs)
        if writer.Write(str(step_path)) != IFSelect_RetDone or step_path.stat().st_size == 0:
            raise RuntimeError("OpenCASCADE failed to write the STEP fixture")

        reader = STEPControl_Reader()
        if reader.ReadFile(str(step_path)) != IFSelect_RetDone or reader.TransferRoots() == 0:
            raise RuntimeError("OpenCASCADE failed to reload the STEP fixture")
        imported = reader.OneShape()
        imported_volume, imported_bounds = measure(imported)
        check_measurements(imported_volume, imported_bounds)

    print(
        json.dumps(
            {
                "status": "qualified",
                "python_version": platform.python_version(),
                "pythonocc_version": getattr(OCC, "VERSION", "unknown"),
                "opencascade_version": opencascade_version(),
                "volume_mm3": volume,
                "bounds_mm": [list(bounds[:3]), list(bounds[3:])],
                "step_round_trip": "passed",
                "tolerance": TOLERANCE,
            }
        )
    )


if __name__ == "__main__":
    main()
