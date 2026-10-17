"""Native solid distance/intersection queries; no geometry publication."""

import itertools
import json
import math
import sys

from OCC.Core.BRepAlgoAPI import BRepAlgoAPI_Common
from OCC.Core.BRepExtrema import BRepExtrema_DistShapeShape
from OCC.Core.BRepGProp import brepgprop
from OCC.Core.GProp import GProp_GProps
from worker import opencascade_version, read_step


def measure(target: object, tool: object) -> dict:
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
    return {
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


def main() -> None:
    arguments = json.load(sys.stdin)
    if "parts" in arguments:
        parts = {item["object_id"]: read_step(item["path"]) for item in arguments["parts"]}
        results = []
        for first, second in itertools.combinations(parts, 2):
            evidence = measure(parts[first], parts[second])
            passed = (
                evidence["relationship"] != "interfering"
                and evidence["distance_mm"] + 1e-6 >= arguments["minimum_clearance"]
            )
            results.append(
                {
                    "target_id": first,
                    "tool_id": second,
                    **evidence,
                    "status": "pass" if passed else "fail",
                }
            )
        result = {
            "backend": "opencascade",
            "opencascade_version": opencascade_version(),
            "pairs": results,
            "status": "pass" if all(item["status"] == "pass" for item in results) else "fail",
            "coverage": "all part pairs at this prescribed configuration",
            "continuous_motion_evaluated": False,
        }
    else:
        result = measure(*(read_step(arguments[key]) for key in ("target_path", "tool_path")))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
