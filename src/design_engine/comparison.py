"""Compare recorded measurements from pinned snapshots, without native recomputation."""

import math
from typing import Any

from design_engine.contracts import CompareRevisionsRequest


def measurement(item: dict[str, Any] | None, metric: str) -> dict[str, Any]:
    unit = {"volume_mm3": "mm^3", "bounds_mm": "mm", "solid_count": "1"}[metric]
    value = item.get("measurements", {}).get(metric) if item else None
    if metric == "bounds_mm":
        valid = (
            isinstance(value, list)
            and len(value) == 2
            and all(isinstance(row, list) and len(row) == 3 for row in value)
            and all(
                type(number) in (float, int) and math.isfinite(number)
                for row in value
                for number in row
            )
        )
    else:
        valid = (
            isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)
        )
    if not valid:
        return {
            "status": "unavailable",
            "reason": "Object or recorded measurement is unavailable",
            "unit": unit,
        }
    return {
        "status": "available",
        "value": value,
        "unit": unit,
        "backend": item.get("measurements", {}).get("backend") if item else None,
    }


def compare_documents(
    request: CompareRevisionsRequest, left: dict[str, Any], right: dict[str, Any]
) -> dict[str, Any]:
    left_objects = {item["id"]: item for item in left["objects"]}
    right_objects = {item["id"]: item for item in right["objects"]}
    selected = (
        request.object_ids
        if request.object_ids is not None
        else list(dict.fromkeys([*left_objects, *right_objects]))
    )
    objects = []
    for object_id in selected:
        a, b = left_objects.get(object_id), right_objects.get(object_id)
        compatible = a is not None and b is not None and a["representation"] == b["representation"]
        metrics = {}
        for metric in request.metrics:
            first, second = measurement(a, metric), measurement(b, metric)
            record: dict[str, Any] = {"left": first, "right": second}
            if first["status"] != "available" or second["status"] != "available":
                record.update(
                    status="unavailable", reason="Both sides require a recorded measurement"
                )
            elif not compatible:
                record.update(status="incomparable", reason="Object representations differ")
            else:
                record["status"] = "available"
                if metric == "bounds_mm":
                    record["delta"] = [
                        [
                            second["value"][row][axis] - first["value"][row][axis]
                            for axis in range(3)
                        ]
                        for row in range(2)
                    ]
                else:
                    record["delta"] = second["value"] - first["value"]
                record["unit"] = first["unit"]
            metrics[metric] = record
        status = "compared" if compatible else "incomparable"
        if a is None:
            status = "only_right" if b is not None else "missing"
        elif b is None:
            status = "only_left"
        objects.append({"object_id": object_id, "status": status, "metrics": metrics})
    return {
        "workspace_id": request.workspace_id,
        "left_revision": request.left_revision,
        "right_revision": request.right_revision,
        "objects": objects,
    }
