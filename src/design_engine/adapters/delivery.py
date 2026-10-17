"""Bounded native/library export workers."""

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class DeliveryFailure(Exception):
    """Manufacturing/export failed before evidence publication."""


def run(payload: dict[str, Any]) -> dict[str, Any]:
    repository = Path(__file__).resolve().parents[3]
    if payload["name"] == "artifact.export" and payload["arguments"]["format"] == "step":
        python = os.environ.get(
            "UGDE_OCC_PYTHON", str(repository / ".data/native-workers/opencascade/bin/python")
        )
        command = [python, str(repository / "worker-envs/opencascade/export_worker.py")]
    else:
        command = [sys.executable, "-m", "design_engine.workers.delivery"]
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
        raise DeliveryFailure(f"Delivery worker could not complete: {exc}") from exc
    if completed.returncode:
        logger.error(
            "Delivery worker failed",
            extra={"operation": payload["name"], "diagnostic": completed.stderr[-2000:]},
        )
        raise DeliveryFailure(
            f"Delivery worker exited {completed.returncode}; see worker diagnostics"
        )
    for line in reversed(completed.stdout.splitlines()):
        try:
            result = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(result, dict) and "backend" in result:
            return result
    raise DeliveryFailure("Delivery worker returned no valid metadata")
