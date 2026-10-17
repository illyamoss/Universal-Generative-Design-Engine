"""Compare declared observables; geometry, meshing and solving stay in native libraries."""

import math
from typing import Any


def assess_solution(report: dict[str, Any]) -> None:
    checks = [
        report.get("residual_convergence", report.get("convergence")),
        report.get("conservation", {}).get("status"),
    ]
    if "not_converged" in checks or "fail" in checks or report["mesh_adequacy"] == "fail":
        status = "fail"
    elif (
        checks == ["converged", "pass"]
        and report["mesh_adequacy"] == "pass"
        and report.get("flow_regime") != "transient"
    ):
        status = "pass"
    else:
        status = "not_evaluated"
    report["solution_adequacy"] = status
    report["solution_adequacy_scope"] = (
        "Declared observables, residuals, global balance and spatial mesh stability only; "
        "does not validate modeling assumptions, local singularities, turbulence wall resolution, "
        "or transient time-step accuracy. Transient adequacy requires separate temporal evidence."
    )


def assess_refinement(
    reports: list[dict[str, Any]], verification: dict[str, Any]
) -> dict[str, Any]:
    """Require two successive stable differences on genuinely finer solved meshes."""
    comparisons = []
    for coarse, fine in zip(reports, reports[1:], strict=False):
        quantities = {}
        for quantity in verification["quantities"]:
            name = quantity["name"]
            previous = coarse["quantities"][name]["value"]
            current = fine["quantities"][name]["value"]
            difference = abs(current - previous)
            scale = max(abs(previous), abs(current))
            tolerance = quantity["absolute_tolerance"] + quantity["relative_tolerance"] * scale
            if not all(math.isfinite(value) for value in (difference, scale, tolerance)):
                raise ValueError(
                    "Nonfinite mesh comparison; observable scale exceeds numeric range"
                )
            quantities[name] = {
                "absolute_change": difference,
                "relative_change": difference / scale if scale else 0.0,
                "allowed_change": tolerance,
                "unit": quantity["unit"],
                "status": "pass" if difference <= tolerance else "fail",
            }
        comparisons.append(
            {
                "increased_element_count": fine["mesh"]["element_count"]
                > coarse["mesh"]["element_count"],
                "quantities": quantities,
            }
        )
    stable = (
        len(reports) >= 3
        and all(comparison["increased_element_count"] for comparison in comparisons)
        and all(
            all(item["status"] == "pass" for item in comparison["quantities"].values())
            for comparison in comparisons[-2:]
        )
    )
    solved = all(
        report.get("residual_convergence", report.get("convergence")) == "converged"
        and report.get("conservation", {}).get("status") == "pass"
        for report in reports
    )
    consistent = (
        bool(reports)
        and reports[0].get("runtime_identity") is not None
        and all(
            report.get("runtime_identity") == reports[0]["runtime_identity"] for report in reports
        )
    )
    return {
        "status": "pass" if stable and solved and consistent else "fail",
        "input_and_runtime_consistent": consistent,
        "method": "two successive observable differences; no extrapolated error bound",
        "comparisons": comparisons,
        "levels": reports,
        "scope": "Only the selected quantities and requested mesh sequence",
    }
