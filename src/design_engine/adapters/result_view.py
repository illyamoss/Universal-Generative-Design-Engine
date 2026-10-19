"""Revision-pinned presentation of existing native result artifacts."""

import json
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from design_engine.adapters import inspection


def frames(output: dict[str, Any]) -> list[dict[str, Any]]:
    measurements = output.get("measurements", {})
    history = measurements.get("increment_field_history", [])
    if history:
        return [{"time": row["time"], "member": row["artifact"]} for row in history]
    return [{"time": measurements.get("physical_time_s") or 0, "member": None}]


def surface(path: Path) -> dict[str, Any]:
    return inspection.run(
        "viewer.result_surface",
        {"name": "viewer.result_surface", "arguments": {}, "sources": [], "result_path": str(path)},
    )


def archive_surface(package: Path, member: str) -> dict[str, Any]:
    # Read exactly a declared member, never extract arbitrary archive paths.
    try:
        with zipfile.ZipFile(package) as archive:
            names = archive.namelist()
            exact = [name for name in names if name == member]
            matches = exact or [name for name in names if name.endswith("/" + member)]
            if len(matches) != 1:
                raise ValueError("Retained result frame is missing or ambiguous")
            info = archive.getinfo(matches[0])
            if info.file_size > 100_000_000 or Path(member).suffix not in {".vtu", ".vtk"}:
                raise ValueError(
                    "Result frame exceeds the visualization budget or has an invalid format"
                )
            with tempfile.TemporaryDirectory(prefix="ugde-frame-") as temporary:
                target = Path(temporary) / ("frame" + Path(member).suffix)
                target.write_bytes(archive.read(info))
                return surface(target)
    except zipfile.BadZipFile as exc:
        raise ValueError("Native result package is corrupt") from exc


def motion(path: Path, workspace: str, revision: str) -> dict[str, Any]:
    if path.stat().st_size > 100_000_000:
        raise ValueError("Motion exceeds visualization budget")
    value: dict[str, Any] = json.loads(path.read_text())
    if value.get("workspace_id") != workspace or value.get("source_revision") != revision:
        raise ValueError("Motion artifact revision identity does not match")
    return value
