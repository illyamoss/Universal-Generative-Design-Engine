"""Native prescribed assembly frame adapter."""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from design_engine.adapters.opencascade import BackendFailure


def poses(definition: dict[str, Any]) -> dict[str, Any]:
    repository = Path(__file__).resolve().parents[3]
    python = os.environ.get(
        "UGDE_OCC_PYTHON", str(repository / ".data/native-workers/opencascade/bin/python")
    )
    try:
        completed = subprocess.run(
            [python, str(repository / "worker-envs/opencascade/assembly_worker.py")],
            input=json.dumps(definition),
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BackendFailure(f"Assembly frame worker could not complete: {exc}") from exc
    if completed.returncode:
        raise BackendFailure("Native assembly frame evaluation failed")
    try:
        result: dict[str, Any] = json.loads(completed.stdout)
    except (ValueError, TypeError) as exc:
        raise BackendFailure("Assembly frame worker returned invalid metadata") from exc
    if not isinstance(result.get("poses"), dict):
        raise BackendFailure("Assembly frame worker returned no poses")
    return result
