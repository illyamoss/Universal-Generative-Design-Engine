"""Bounded subprocess adapters for CAD queries and PyVista evidence."""

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class InspectionFailure(Exception):
    """An inspection worker failed without publishing evidence."""


def run(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    repository = Path(__file__).resolve().parents[3]
    if name in {"inspection.cad_clearance", "inspection.assembly_interference"}:
        python = os.environ.get(
            "UGDE_OCC_PYTHON", str(repository / ".data/native-workers/opencascade/bin/python")
        )
        command = [python, str(repository / "worker-envs/opencascade/inspection_worker.py")]
    else:
        command = [sys.executable, "-m", "design_engine.workers.inspection"]
    try:
        completed = subprocess.run(
            command,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InspectionFailure(f"Inspection worker could not complete: {exc}") from exc
    if completed.returncode:
        logger.error(
            "Inspection worker failed",
            extra={
                "operation": name,
                "diagnostic": completed.stderr[-2000:],
                "returncode": completed.returncode,
            },
        )
        raise InspectionFailure(
            f"Inspection worker exited {completed.returncode}; check the qualified backend installation and worker diagnostics"
        )
    for line in reversed(completed.stdout.splitlines()):
        try:
            result = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(result, dict) and "backend" in result:
            return result
    raise InspectionFailure("Inspection worker returned no valid evidence")
