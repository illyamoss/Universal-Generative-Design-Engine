"""Prescribed frame composition using native gp transformations, not a joint solver."""

import json
import math
import sys

from OCC.Core.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from worker import opencascade_version

CLOSURE_POSITION_TOLERANCE_MM = 1e-4
CLOSURE_ORIENTATION_TOLERANCE_RAD = 1e-6


def frame(arguments: dict) -> object:
    transform = gp_Trsf()
    transform.SetRotation(
        gp_Ax1(gp_Pnt(), gp_Dir(*arguments["axis"])), math.radians(arguments["angle_deg"])
    )
    transform.SetTranslationPart(gp_Vec(*arguments["origin"]))
    return transform


def matrix(transform: object) -> list[list[float]]:
    return [[transform.Value(row, column) for column in range(1, 5)] for row in range(1, 4)]


def rotation(axis: tuple[int, int, int], angle: float) -> object:
    transform = gp_Trsf()
    transform.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(*axis)), math.radians(angle))
    return transform


def closure_errors(parent: object, child: object, kind: str) -> tuple[float, float]:
    parent_matrix = matrix(parent)
    child_matrix = matrix(child)
    delta = [child_matrix[row][3] - parent_matrix[row][3] for row in range(3)]
    parent_axis = [parent_matrix[row][2] for row in range(3)]
    child_axis = [child_matrix[row][2] for row in range(3)]
    axis_dot = max(-1.0, min(1.0, sum(a * b for a, b in zip(parent_axis, child_axis, strict=True))))
    if kind == "slider":
        axial = sum(a * b for a, b in zip(delta, parent_axis, strict=True))
        position_error = math.sqrt(
            sum((v - axial * a) ** 2 for v, a in zip(delta, parent_axis, strict=True))
        )
    else:
        position_error = math.sqrt(sum(value * value for value in delta))
    if kind in {"revolute", "slider"}:
        orientation_error = math.acos(axis_dot)
    elif kind == "fixed":
        relative_trace = sum(
            parent_matrix[row][axis] * child_matrix[row][axis]
            for axis in range(3)
            for row in range(3)
        )
        orientation_error = math.acos(max(-1.0, min(1.0, (relative_trace - 1) / 2)))
    else:
        orientation_error = 0.0
    return position_error, orientation_error


def main() -> None:
    definition = json.load(sys.stdin)
    frames = {
        part["object_id"]: {item["name"]: frame(item) for item in part["frames"]}
        for part in definition["parts"]
    }
    poses = {definition["root_id"]: frame(definition["root_pose"])}
    pending = list(definition["joints"])
    while pending:
        progress = False
        for joint in list(pending):
            if joint["parent_id"] not in poses:
                continue
            motion = gp_Trsf()
            if joint["kind"] == "revolute":
                motion = rotation((0, 0, 1), joint["position"])
            elif joint["kind"] == "slider":
                motion.SetTranslation(gp_Vec(0, 0, joint["position"]))
            elif joint["kind"] == "ball":
                x, y, z = joint["position"]
                motion = (
                    rotation((1, 0, 0), x)
                    .Multiplied(rotation((0, 1, 0), y))
                    .Multiplied(rotation((0, 0, 1), z))
                )
            poses[joint["child_id"]] = (
                poses[joint["parent_id"]]
                .Multiplied(frames[joint["parent_id"]][joint["parent_frame"]])
                .Multiplied(motion)
                .Multiplied(frames[joint["child_id"]][joint["child_frame"]].Inverted())
            )
            pending.remove(joint)
            progress = True
        if not progress:
            raise ValueError("Assembly graph cannot be evaluated as a rooted tree")
    all_joints = [*definition["joints"], *definition.get("closure_joints", [])]
    joint_frames = {
        joint["id"]: poses[joint["parent_id"]].Multiplied(
            frames[joint["parent_id"]][joint["parent_frame"]]
        )
        for joint in all_joints
    }
    closures = []
    for joint in definition.get("closure_joints", []):
        child_frame = poses[joint["child_id"]].Multiplied(
            frames[joint["child_id"]][joint["child_frame"]]
        )
        position_error, orientation_error = closure_errors(
            joint_frames[joint["id"]], child_frame, joint["kind"]
        )
        closures.append(
            {
                "joint_id": joint["id"],
                "position_error_mm": position_error,
                "orientation_error_rad": orientation_error,
                "status": "pass"
                if position_error <= CLOSURE_POSITION_TOLERANCE_MM
                and orientation_error <= CLOSURE_ORIENTATION_TOLERANCE_RAD
                else "fail",
            }
        )
    print(
        json.dumps(
            {
                "backend": "opencascade",
                "opencascade_version": opencascade_version(),
                "poses": {identity: matrix(transform) for identity, transform in poses.items()},
                "joint_frames": {
                    identity: matrix(transform) for identity, transform in joint_frames.items()
                },
                "closure_checks": closures,
            }
        )
    )


if __name__ == "__main__":
    main()
