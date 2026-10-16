"""Process boundary for Manifold geometry and GLB preview creation."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any


class BackendFailure(Exception):
    pass


def create_box(size_mm: tuple[float, float, float], output: Path) -> dict[str, Any]:
    environment = dict(os.environ)
    process = subprocess.run(
        [sys.executable, "-m", "design_engine.workers.geometry"],
        input=json.dumps({"size_mm": size_mm, "output_path": str(output)}),
        text=True,
        capture_output=True,
        timeout=30,
        env=environment,
        check=False,
    )
    if process.returncode != 0:
        diagnostic = process.stderr[-1000:].strip()
        if not diagnostic:
            diagnostic = f"Manifold worker exited with code {process.returncode}"
        raise BackendFailure(diagnostic)
    try:
        result: dict[str, Any] = json.loads(process.stdout)
    except (ValueError, TypeError) as exc:
        raise BackendFailure("Manifold worker returned invalid metadata") from exc
    if not output.exists() or output.stat().st_size == 0:
        raise BackendFailure("Manifold worker produced no preview")
    return result
