"""PyChrono rigid-body simulation worker; native handles never leave this process."""

import json
import math
import sys
from pathlib import Path
from typing import Any

import pychrono as chrono

MAX_TRANSLATION_RESIDUAL_M = 1e-5
MAX_ORIENTATION_RESIDUAL_RAD = 1e-4


def vector(values: list[float] | tuple[float, float, float]) -> Any:
    return chrono.ChVector3d(*(float(value) for value in values))


def quaternion(rotation: list[list[float]]) -> Any:
    trace = rotation[0][0] + rotation[1][1] + rotation[2][2]
    if trace > 0:
        scale = math.sqrt(trace + 1.0) * 2
        values = (
            0.25 * scale,
            (rotation[2][1] - rotation[1][2]) / scale,
            (rotation[0][2] - rotation[2][0]) / scale,
            (rotation[1][0] - rotation[0][1]) / scale,
        )
    elif rotation[0][0] > rotation[1][1] and rotation[0][0] > rotation[2][2]:
        scale = math.sqrt(1.0 + rotation[0][0] - rotation[1][1] - rotation[2][2]) * 2
        values = (
            (rotation[2][1] - rotation[1][2]) / scale,
            0.25 * scale,
            (rotation[0][1] + rotation[1][0]) / scale,
            (rotation[0][2] + rotation[2][0]) / scale,
        )
    elif rotation[1][1] > rotation[2][2]:
        scale = math.sqrt(1.0 + rotation[1][1] - rotation[0][0] - rotation[2][2]) * 2
        values = (
            (rotation[0][2] - rotation[2][0]) / scale,
            (rotation[0][1] + rotation[1][0]) / scale,
            0.25 * scale,
            (rotation[1][2] + rotation[2][1]) / scale,
        )
    else:
        scale = math.sqrt(1.0 + rotation[2][2] - rotation[0][0] - rotation[1][1]) * 2
        values = (
            (rotation[1][0] - rotation[0][1]) / scale,
            (rotation[0][2] + rotation[2][0]) / scale,
            (rotation[1][2] + rotation[2][1]) / scale,
            0.25 * scale,
        )
    magnitude = math.sqrt(sum(value * value for value in values))
    if not math.isfinite(magnitude) or magnitude < 1e-12:
        raise ValueError("Part pose does not contain a valid rigid rotation")
    return chrono.ChQuaterniond(*(value / magnitude for value in values))


def world_frame(matrix: list[list[float]]) -> Any:
    origin_m = [matrix[row][3] * 1e-3 for row in range(3)]
    rotation = [row[:3] for row in matrix]
    return chrono.ChFramed(vector(origin_m), quaternion(rotation))


def norm(values: tuple[float, float, float]) -> float:
    return math.sqrt(sum(value * value for value in values))


def coordinates(value: Any) -> tuple[float, float, float]:
    return (float(value.x), float(value.y), float(value.z))


def rotation_residual(first: Any, second: Any, kind: str) -> float:
    if kind == "ball":
        return 0.0
    axis = vector((0, 0, 1))
    first_axis = coordinates(first.GetRot().Rotate(axis))
    second_axis = coordinates(second.GetRot().Rotate(axis))
    if kind in {"revolute", "slider"}:
        dot = sum(a * b for a, b in zip(first_axis, second_axis, strict=True))
        return math.acos(max(-1.0, min(1.0, dot / (norm(first_axis) * norm(second_axis)))))
    first_rotation = first.GetRot()
    second_rotation = second.GetRot()
    dot = sum(
        getattr(first_rotation, field) * getattr(second_rotation, field)
        for field in ("e0", "e1", "e2", "e3")
    )
    return 2 * math.acos(max(0.0, min(1.0, abs(dot))))


def joint_residual(link: Any, kind: str) -> tuple[float, float, tuple[float, float, float]]:
    first = link.GetFrame1Abs()
    second = link.GetFrame2Abs()
    delta = tuple(
        b - a
        for a, b in zip(coordinates(first.GetPos()), coordinates(second.GetPos()), strict=True)
    )
    position_delta = delta
    if kind == "slider":
        axis = coordinates(first.GetRot().Rotate(vector((0, 0, 1))))
        axial = sum(a * b for a, b in zip(delta, axis, strict=True))
        delta = tuple(
            value - axial * direction for value, direction in zip(delta, axis, strict=True)
        )
    return norm(delta), rotation_residual(first, second, kind), position_delta


def body_pose(body: Any, local_center_m: list[float]) -> list[list[float]]:
    rotation = body.GetRot()
    basis = [
        coordinates(rotation.Rotate(vector(axis))) for axis in ((1, 0, 0), (0, 1, 0), (0, 0, 1))
    ]
    origin_m = coordinates(
        body.GetPos() + rotation.Rotate(vector(tuple(-value for value in local_center_m)))
    )
    return [
        [basis[column][row] for column in range(3)] + [origin_m[row] * 1000] for row in range(3)
    ]


def apply_limits(link: Any, joint: dict[str, Any]) -> None:
    if joint["kind"] == "fixed" or joint.get("lower") is None:
        return
    if joint["kind"] == "revolute":
        # Chrono lock limits use sin(angle/2), not a multi-turn angular coordinate.
        # An interval covering the whole circle has no physical angular stop.
        if joint["upper"] - joint["lower"] >= 360:
            return
        center = (joint["lower"] + joint["upper"]) / 2
        lower, upper = (
            math.radians(joint["lower"] - center),
            math.radians(joint["upper"] - center),
        )
        limit = link.LimitRz()
    elif joint["kind"] == "slider":
        lower, upper = (
            (joint["lower"] - joint["position"]) * 1e-3,
            (joint["upper"] - joint["position"]) * 1e-3,
        )
        limit = link.LimitZ()
    else:
        for index, method, low, high in zip(
            range(3),
            (link.LimitRx, link.LimitRy, link.LimitRz),
            joint["lower"],
            joint["upper"],
            strict=True,
        ):
            coordinate = float(joint["position"][index])
            limit = method()
            limit.SetMin(math.radians(low - coordinate))
            limit.SetMax(math.radians(high - coordinate))
            limit.SetActive(True)
        return
    limit.SetMin(lower)
    limit.SetMax(upper)
    limit.SetActive(True)


def has_unilateral_limits(joint: dict[str, Any]) -> bool:
    return (
        joint["kind"] != "fixed"
        and joint.get("lower") is not None
        and not (joint["kind"] == "revolute" and joint["upper"] - joint["lower"] >= 360)
    )


def current_runtime_version() -> str:
    metadata = next(Path(sys.prefix, "conda-meta").glob("pychrono-*.json"), None)
    if metadata is None:
        raise RuntimeError("The locked PyChrono runtime metadata is missing")
    version = json.loads(metadata.read_text(encoding="utf-8"))["version"]
    if version != "10.0.0":
        raise RuntimeError(f"Unsupported PyChrono runtime version: {version}")
    return version


def simulate(arguments: dict[str, Any]) -> dict[str, Any]:
    version = current_runtime_version()
    definition = arguments["definition"]
    placement = arguments["placement"]
    closure_checks = placement["closure_checks"]
    if any(item["status"] != "pass" for item in closure_checks):
        raise ValueError("Closed-loop attachment frames do not close at the starting pose")

    system = chrono.ChSystemNSC()
    system.SetGravitationalAcceleration(vector(arguments["gravity_m_s2"]))
    system.SetTimestepperType(chrono.ChTimestepper.Type_EULER_IMPLICIT_PROJECTED)
    joints = [*definition["joints"], *definition.get("closure_joints", [])]
    # SparseQR solves bilateral equations only. Joint stops are inequalities and
    # require Chrono's variational-inequality solver, not equality constraints.
    limited = any(has_unilateral_limits(joint) for joint in joints)
    solver = chrono.ChSolverBB() if limited else chrono.ChSolverSparseQR()
    if limited:
        solver.SetMaxIterations(2000)
        solver.SetTolerance(1e-12)
    if hasattr(solver, "SetVerbose"):
        solver.SetVerbose(False)
    system.SetSolver(solver)

    bodies: dict[str, Any] = {}
    local_centers: dict[str, list[float]] = {}
    for part in arguments["parts"]:
        identity = part["object_id"]
        pose = placement["poses"][identity]
        rotation = [row[:3] for row in pose]
        origin_m = [pose[row][3] * 1e-3 for row in range(3)]
        center_local = part["center_of_mass_local_m"]
        center_offset = coordinates(quaternion(rotation).Rotate(vector(center_local)))
        center_world = [origin_m[index] + center_offset[index] for index in range(3)]
        inertia = part["inertia_local_kg_m2"]
        diagonal = [inertia[index][index] for index in range(3)]
        products = [inertia[0][1], inertia[0][2], inertia[1][2]]
        if (
            not math.isfinite(part["mass_kg"])
            or part["mass_kg"] <= 0
            or any(value <= 0 or not math.isfinite(value) for value in diagonal)
            or any(not math.isfinite(value) for value in products)
        ):
            raise ValueError(f"Part {identity} has mass or inertia below the supported SI range")
        body = chrono.ChBody()
        body.SetPos(vector(center_world))
        body.SetRot(quaternion(rotation))
        body.SetMass(part["mass_kg"])
        body.SetInertiaXX(vector(diagonal))
        body.SetInertiaXY(vector(products))
        if identity == definition["root_id"]:
            body.SetFixed(True)
        system.AddBody(body)
        bodies[identity] = body
        local_centers[identity] = center_local

    drives = {item["joint_id"]: item for item in arguments["drives"]}
    links: dict[str, Any] = {}
    for joint in joints:
        drive = drives.get(joint["id"])
        if drive is not None:
            expected_unit = "rad/s" if joint["kind"] == "revolute" else "m/s"
            if joint["kind"] not in {"revolute", "slider"} or drive["unit"] != expected_unit:
                raise ValueError(f"Drive {joint['id']} requires a compatible revolute/slider joint")
            position = joint.get("position", 0.0)
            low = joint.get("lower")
            high = joint.get("upper")
            traveled = drive["speed"] * arguments["duration_s"]
            final_position = (
                position + math.degrees(traveled)
                if joint["kind"] == "revolute"
                else position + traveled * 1000
            )
            if low is not None and high is not None and not low <= final_position <= high:
                raise ValueError(f"Drive {joint['id']} would exceed its declared joint limits")
            link = (
                chrono.ChLinkMotorRotationSpeed()
                if joint["kind"] == "revolute"
                else chrono.ChLinkMotorLinearSpeed()
            )
            link.Initialize(
                bodies[joint["child_id"]],
                bodies[joint["parent_id"]],
                world_frame(placement["joint_frames"][joint["id"]]),
            )
            link.SetSpeedFunction(chrono.ChFunctionConst(drive["speed"]))
        else:
            link_type = {
                "fixed": chrono.ChLinkLockLock,
                "revolute": chrono.ChLinkLockRevolute,
                "slider": chrono.ChLinkLockPrismatic,
                "ball": chrono.ChLinkLockSpherical,
            }[joint["kind"]]
            link = link_type()
            frame = world_frame(placement["joint_frames"][joint["id"]])
            if joint["kind"] == "revolute" and has_unilateral_limits(joint):
                # Center the finite allowed interval on the monotone quaternion
                # half-angle branch. Preserve the starting physical coordinate
                # by rotating only the free marker coordinate about joint Z.
                center = (joint["lower"] + joint["upper"]) / 2
                offset = chrono.QuatFromAngleZ(math.radians(joint["position"] - center))
                child_frame = chrono.ChFramed(frame.GetPos(), frame.GetRot() * offset)
                link.Initialize(
                    bodies[joint["child_id"]], bodies[joint["parent_id"]], False, child_frame, frame
                )
            else:
                link.Initialize(bodies[joint["child_id"]], bodies[joint["parent_id"]], frame)
            apply_limits(link, joint)
        system.AddLink(link)
        links[joint["id"]] = link

    duration_steps = round(arguments["duration_s"] / arguments["time_step_s"])
    sample_stride = round(arguments["sample_interval_s"] / arguments["time_step_s"])
    samples = []
    maximum_translation_residual_m = 0.0
    maximum_orientation_residual_rad = 0.0

    def collect(sample_index: int) -> None:
        nonlocal maximum_translation_residual_m, maximum_orientation_residual_rad
        residuals = {
            joint["id"]: joint_residual(links[joint["id"]], joint["kind"]) for joint in joints
        }
        time_s = sample_index * arguments["time_step_s"]
        poses = {
            identity: body_pose(body, local_centers[identity]) for identity, body in bodies.items()
        }
        numeric_evidence = [
            time_s,
            *(
                component
                for residual in residuals.values()
                for component in (residual[0], residual[1], *residual[2])
            ),
            *(value for pose in poses.values() for row in pose for value in row),
        ]
        if not all(math.isfinite(value) for value in numeric_evidence):
            raise ValueError("Project Chrono returned non-finite motion or constraint evidence")
        maximum_translation_residual_m = max(
            maximum_translation_residual_m,
            *(value[0] for value in residuals.values()),
        )
        maximum_orientation_residual_rad = max(
            maximum_orientation_residual_rad,
            *(value[1] for value in residuals.values()),
        )
        samples.append(
            {
                "time_s": time_s,
                "poses_mm": poses,
                "maximum_constraint_translation_residual_m": max(
                    (value[0] for value in residuals.values()), default=0.0
                ),
                "maximum_constraint_orientation_residual_rad": max(
                    (value[1] for value in residuals.values()), default=0.0
                ),
                "joint_constraint_residuals": {
                    identity: {
                        "translation_m": value[0],
                        "orientation_rad": value[1],
                        "position_delta_m": value[2],
                    }
                    for identity, value in residuals.items()
                },
            }
        )

    collect(0)
    for index in range(1, duration_steps + 1):
        system.DoStepDynamics(arguments["time_step_s"])
        if index % sample_stride == 0:
            collect(index)

    constraints_pass = (
        maximum_translation_residual_m <= MAX_TRANSLATION_RESIDUAL_M
        and maximum_orientation_residual_rad <= MAX_ORIENTATION_RESIDUAL_RAD
    )
    return {
        "backend": "projectchrono",
        "version": version,
        "integrator": "EULER_IMPLICIT_PROJECTED",
        "linear_solver": "BARZILAIBORWEIN" if limited else "SPARSE_QR",
        "revolute_limit_convention": "periodic angle; intervals spanning at least 360 degrees have no angular stop; prescribed drive travel remains bounded",
        "unit_system": "SI (m, kg, s), Z-up",
        "duration_s": arguments["duration_s"],
        "time_step_s": arguments["time_step_s"],
        "sample_interval_s": arguments["sample_interval_s"],
        "solver_steps": duration_steps,
        "constraint_status": "pass" if constraints_pass else "fail",
        "maximum_constraint_translation_residual_m": maximum_translation_residual_m,
        "maximum_constraint_orientation_residual_rad": maximum_orientation_residual_rad,
        "constraint_translation_tolerance_m": MAX_TRANSLATION_RESIDUAL_M,
        "constraint_orientation_tolerance_rad": MAX_ORIENTATION_RESIDUAL_RAD,
        "samples": samples,
    }


def main() -> None:
    try:
        arguments = json.load(sys.stdin)
        print(json.dumps(simulate(arguments), allow_nan=False))
    except Exception as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}))
        raise


if __name__ == "__main__":
    main()
