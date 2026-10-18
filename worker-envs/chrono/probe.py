"""Fail fast when the isolated Chrono multibody runtime is incomplete."""

import json
import sys
from pathlib import Path

import pychrono as chrono


def main() -> None:
    metadata = next(Path(sys.prefix, "conda-meta").glob("pychrono-*.json"), None)
    if metadata is None or json.loads(metadata.read_text(encoding="utf-8"))["version"] != "10.0.0":
        raise RuntimeError("The assembly worker requires the locked PyChrono 10.0.0 runtime")
    required = (
        "ChSystemNSC",
        "ChBody",
        "ChLinkLockLock",
        "ChLinkLockRevolute",
        "ChLinkLockPrismatic",
        "ChLinkLockSpherical",
        "ChLinkMotorRotationSpeed",
        "ChLinkMotorLinearSpeed",
        "ChFunctionConst",
        "ChSolverSparseQR",
        "ChTimestepper",
    )
    missing = [name for name in required if not hasattr(chrono, name)]
    if missing:
        raise RuntimeError(f"PyChrono is missing required multibody bindings: {missing}")
    system = chrono.ChSystemNSC()
    system.SetTimestepperType(chrono.ChTimestepper.Type_EULER_IMPLICIT_PROJECTED)
    system.SetSolver(chrono.ChSolverSparseQR())
    system.DoStepDynamics(0.001)
    print("PyChrono 10.0.0 multibody bindings ready")


if __name__ == "__main__":
    main()
