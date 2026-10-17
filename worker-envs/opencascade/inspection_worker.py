"""Native solid distance/intersection queries; no geometry publication."""

import json
import math
import sys

from OCC.Core.BRepAlgoAPI import BRepAlgoAPI_Common
from OCC.Core.BRepExtrema import BRepExtrema_DistShapeShape
from OCC.Core.BRepGProp import brepgprop
from OCC.Core.GProp import GProp_GProps
from worker import opencascade_version, read_step


def main() -> None:
    arguments = json.load(sys.stdin)
    target, tool = (read_step(arguments[key]) for key in ("target_path", "tool_path"))
    distance = BRepExtrema_DistShapeShape(target, tool)
    distance.Perform()
    if not distance.IsDone() or distance.NbSolution() == 0:
        raise RuntimeError("OpenCASCADE minimum distance query failed")
    common = BRepAlgoAPI_Common(target, tool)
    if not common.IsDone():
        raise RuntimeError("OpenCASCADE interference query failed")
    properties = GProp_GProps()
    brepgprop.VolumeProperties(common.Shape(), properties)
    volume = properties.Mass()
    clearance = distance.Value()
    if not math.isfinite(volume) or not math.isfinite(clearance) or volume < -1e-6:
        raise RuntimeError("OpenCASCADE returned invalid clearance evidence")
    interfering = volume > 1e-6
    print(
        json.dumps(
            {
                "distance_mm": 0.0 if interfering else clearance,
                "intersection_volume_mm3": max(0.0, volume),
                "relationship": "interfering"
                if interfering
                else "touching"
                if clearance <= 1e-6
                else "separated",
                "nearest_points_mm": [
                    list(distance.PointOnShape1(1).Coord()),
                    list(distance.PointOnShape2(1).Coord()),
                ],
                "tolerance_mm": 1e-6,
                "volume_tolerance_mm3": 1e-6,
                "backend": "opencascade",
                "opencascade_version": opencascade_version(),
            }
        )
    )


if __name__ == "__main__":
    main()
