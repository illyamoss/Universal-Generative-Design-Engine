"""Prescribed frame composition using native gp transformations, not a joint solver."""

import json
import math
import sys

from OCC.Core.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from worker import opencascade_version


def frame(arguments: dict) -> object:
    transform = gp_Trsf()
    transform.SetRotation(
        gp_Ax1(gp_Pnt(), gp_Dir(*arguments["axis"])), math.radians(arguments["angle_deg"])
    )
    transform.SetTranslationPart(gp_Vec(*arguments["origin"]))
    return transform


def rotation(axis: tuple[int, int, int], angle: float) -> object:
    transform = gp_Trsf()
    transform.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(*axis)), math.radians(angle))
    return transform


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
    print(
        json.dumps(
            {
                "backend": "opencascade",
                "opencascade_version": opencascade_version(),
                "poses": {
                    identity: [[transform.Value(i, j) for j in range(1, 5)] for i in range(1, 4)]
                    for identity, transform in poses.items()
                },
            }
        )
    )


if __name__ == "__main__":
    main()
