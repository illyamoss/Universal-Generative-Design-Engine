"""Exact CAD mass properties and sampled-motion interference queries."""

import itertools
import json
import math
import sys

from OCC.Core.Bnd import Bnd_Box
from OCC.Core.BRepAlgoAPI import BRepAlgoAPI_Common
from OCC.Core.BRepBndLib import brepbndlib
from OCC.Core.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCC.Core.BRepExtrema import BRepExtrema_DistShapeShape
from OCC.Core.BRepGProp import brepgprop
from OCC.Core.gp import gp_Trsf
from OCC.Core.GProp import GProp_GProps
from worker import opencascade_version, read_step

DISTANCE_TOLERANCE_MM = 1e-6
VOLUME_TOLERANCE_MM3 = 1e-6


def mass_properties(arguments: dict) -> dict:
    parts = []
    for item in arguments["parts"]:
        shape = read_step(item["path"])
        properties = GProp_GProps()
        brepgprop.VolumeProperties(shape, properties)
        volume_mm3 = properties.Mass()
        density = item["density_kg_m3"]
        if (
            not math.isfinite(volume_mm3)
            or volume_mm3 <= 0
            or not math.isfinite(density)
            or not 0 < density <= 1_000_000
        ):
            raise ValueError(
                f"Part {item['object_id']} requires positive CAD volume and valid density"
            )
        center = properties.CentreOfMass()
        inertia = properties.MatrixOfInertia()
        inertia_local = [
            [inertia.Value(row, column) * density * 1e-15 for column in range(1, 4)]
            for row in range(1, 4)
        ]
        mass = volume_mm3 * density * 1e-9
        center_local = [center.X() * 1e-3, center.Y() * 1e-3, center.Z() * 1e-3]
        if not all(
            math.isfinite(value)
            for value in [mass, *center_local, *(value for row in inertia_local for value in row)]
        ):
            raise ValueError(f"Part {item['object_id']} has non-finite mass properties")
        parts.append(
            {
                "object_id": item["object_id"],
                "mass_kg": mass,
                "center_of_mass_local_m": center_local,
                "inertia_local_kg_m2": inertia_local,
                "volume_mm3": volume_mm3,
                "density_kg_m3": density,
            }
        )
    return {"backend": "opencascade", "version": opencascade_version(), "parts": parts}


def transformed(shape: object, matrix: list[list[float]]) -> object:
    if len(matrix) != 3 or any(len(row) != 4 for row in matrix):
        raise ValueError("Motion transforms must be 3 by 4 rigid matrices")
    values = [float(value) for row in matrix for value in row]
    if not all(math.isfinite(value) for value in values):
        raise ValueError("Motion transforms must be finite")
    transform = gp_Trsf()
    transform.SetValues(*values)
    result = BRepBuilderAPI_Transform(shape, transform, True)
    if not result.IsDone():
        raise RuntimeError("OpenCASCADE could not place a motion sample")
    return result.Shape()


def interfere(target: object, tool: object) -> tuple[float, float]:
    distance = BRepExtrema_DistShapeShape(target, tool)
    distance.Perform()
    if not distance.IsDone() or distance.NbSolution() == 0:
        raise RuntimeError("OpenCASCADE motion distance query failed")
    distance_mm = distance.Value()
    if not math.isfinite(distance_mm):
        raise RuntimeError("OpenCASCADE returned invalid motion distance")
    if distance_mm > DISTANCE_TOLERANCE_MM:
        return distance_mm, 0.0
    common = BRepAlgoAPI_Common(target, tool)
    if not common.IsDone():
        raise RuntimeError("OpenCASCADE motion intersection query failed")
    properties = GProp_GProps()
    brepgprop.VolumeProperties(common.Shape(), properties)
    volume_mm3 = properties.Mass()
    distance_mm = distance.Value()
    if (
        not math.isfinite(volume_mm3)
        or not math.isfinite(distance_mm)
        or volume_mm3 < -VOLUME_TOLERANCE_MM3
    ):
        raise RuntimeError("OpenCASCADE returned invalid motion-interference evidence")
    volume_mm3 = max(0.0, volume_mm3)
    return (0.0 if volume_mm3 > VOLUME_TOLERANCE_MM3 else distance_mm, volume_mm3)


def motion_interference(arguments: dict) -> dict:
    parts = {item["object_id"]: read_step(item["path"]) for item in arguments["parts"]}
    pair_results = {
        pair: {
            "target_id": pair[0],
            "tool_id": pair[1],
            "minimum_distance_mm": math.inf,
            "maximum_intersection_volume_mm3": 0.0,
            "first_interference_time_s": None,
            "status": "pass",
        }
        for pair in itertools.combinations(parts, 2)
    }
    checked = 0
    bounded_rejections = 0
    for sample in arguments["samples"]:
        sample_shapes = {
            identity: transformed(parts[identity], sample["poses_mm"][identity])
            for identity in parts
        }
        boxes = {}
        for identity, shape in sample_shapes.items():
            box = Bnd_Box()
            brepbndlib.AddOptimal(shape, box, False, False)
            boxes[identity] = box
        for pair, evidence in pair_results.items():
            checked += 1
            bound = boxes[pair[0]].Distance(boxes[pair[1]])
            if (
                bound > evidence["minimum_distance_mm"]
                and bound > arguments["minimum_clearance_mm"] + DISTANCE_TOLERANCE_MM
            ):
                # Native bounding boxes prove both no overlap and no improvement
                # of the already measured trajectory minimum. Never skip an
                # initial pair or an uncertain/touching configuration.
                bounded_rejections += 1
                continue
            distance_mm, volume_mm3 = interfere(sample_shapes[pair[0]], sample_shapes[pair[1]])
            evidence["minimum_distance_mm"] = min(evidence["minimum_distance_mm"], distance_mm)
            evidence["maximum_intersection_volume_mm3"] = max(
                evidence["maximum_intersection_volume_mm3"], volume_mm3
            )
            violates = (
                volume_mm3 > VOLUME_TOLERANCE_MM3
                or distance_mm + DISTANCE_TOLERANCE_MM < arguments["minimum_clearance_mm"]
            )
            if violates:
                evidence["status"] = "fail"
                if evidence["first_interference_time_s"] is None:
                    evidence["first_interference_time_s"] = sample["time_s"]
    return {
        "backend": "opencascade",
        "version": opencascade_version(),
        "method": "native B-Rep bounds pruning; exact minimum distance and Boolean intersection where required",
        "status": "pass"
        if all(item["status"] == "pass" for item in pair_results.values())
        else "fail",
        "pairs": [
            {
                **item,
                "minimum_distance_mm": item["minimum_distance_mm"]
                if math.isfinite(item["minimum_distance_mm"])
                else None,
            }
            for item in pair_results.values()
        ],
        "checked_pair_samples": checked,
        "native_bounds_rejections": bounded_rejections,
        "sample_count": len(arguments["samples"]),
        "checked_times_s": [sample["time_s"] for sample in arguments["samples"]],
        "coverage": "exact B-Rep clearance at every reported time sample",
        "continuous_motion_evaluated": False,
        "minimum_clearance_mm": arguments["minimum_clearance_mm"],
        "distance_tolerance_mm": DISTANCE_TOLERANCE_MM,
        "intersection_volume_tolerance_mm3": VOLUME_TOLERANCE_MM3,
    }


def main() -> None:
    arguments = json.load(sys.stdin)
    if arguments["action"] == "mass_properties":
        result = mass_properties(arguments)
    elif arguments["action"] == "motion_interference":
        result = motion_interference(arguments)
    else:
        raise ValueError("Unsupported assembly motion worker action")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
