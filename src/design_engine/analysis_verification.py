"""Compare declared observables; geometry, meshing and solving stay in native libraries."""

import math
from typing import Any

# Allows binary float roundoff in equal-duration schedules, below the solver input precision.
TIME_SCHEDULE_RELATIVE_TOLERANCE = 1e-12


def assess_solution(report: dict[str, Any]) -> None:
    checks = [
        report.get("residual_convergence", report.get("convergence")),
        report.get("conservation", {}).get("status"),
    ]
    temporal = report.get("temporal_adequacy", "not_evaluated")
    turbulent = report.get("turbulence_model", "none") != "none"
    wall_status = (report.get("wall_resolution") or {}).get("status", "not_evaluated")
    if (
        "not_converged" in checks
        or "fail" in checks
        or report["mesh_adequacy"] == "fail"
        or temporal == "fail"
        or (turbulent and wall_status == "fail")
    ):
        status = "fail"
    elif (
        checks == ["converged", "pass"]
        and report["mesh_adequacy"] == "pass"
        and (
            report.get("flow_regime", report.get("mechanical_regime")) != "transient"
            or temporal == "pass"
        )
        and (not turbulent or wall_status == "pass")
    ):
        status = "pass"
    else:
        status = "not_evaluated"
    report["solution_adequacy"] = status
    report["solution_adequacy_scope"] = (
        "Declared observables, residuals, global balance and spatial mesh stability only; "
        "transient adequacy also requires the requested time-step study, and turbulent RANS "
        "requires its declared SU2 wall-resolution band. This does not validate modeling "
        "assumptions, local singularities or unmodeled physics."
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
    status = "pass" if stable and solved and consistent else "fail"
    if (
        stable
        and consistent
        and all(
            report.get("convergence") == "converged"
            and report.get("conservation", {}).get("status") in {"pass", "not_evaluated"}
            for report in reports
        )
        and any(
            report.get("conservation", {}).get("status") == "not_evaluated" for report in reports
        )
    ):
        status = "not_evaluated"
    wall_status = _wall_resolution_status(reports)
    if wall_status == "fail":
        status = "fail"
    elif wall_status == "not_evaluated":
        status = "not_evaluated"
    return {
        "status": status,
        "input_and_runtime_consistent": consistent,
        "method": "two successive observable differences; no extrapolated error bound",
        "comparisons": comparisons,
        "levels": reports,
        "scope": "Only the selected quantities and requested mesh sequence",
        "wall_resolution_status": wall_status,
    }


def assess_temporal_refinement(
    reports: list[dict[str, Any]], verification: dict[str, Any]
) -> dict[str, Any]:
    """Require stable declared time observables on one mesh over one physical duration."""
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
                    "Nonfinite temporal comparison; observable scale exceeds numeric range"
                )
            quantities[name] = {
                "absolute_change": difference,
                "relative_change": difference / scale if scale else 0.0,
                "allowed_change": tolerance,
                "unit": quantity["unit"],
                "time_reduction": quantity.get("time_reduction", "final"),
                "status": "pass" if difference <= tolerance else "fail",
            }
        comparisons.append({"quantities": quantities})

    factors = [report.get("time_step_refinement_factor") for report in reports]
    increasing = _factors_increase(factors)
    schedule_consistent = _temporal_schedule_consistent(reports, factors)
    same_duration = _same_physical_duration(reports)
    mesh_identity = reports[0].get("mesh_identity") if reports else None
    same_mesh = mesh_identity is not None and all(
        report.get("mesh_identity") == mesh_identity for report in reports
    )
    runtime_identity = reports[0].get("runtime_identity") if reports else None
    same_runtime = runtime_identity is not None and all(
        report.get("runtime_identity") == runtime_identity for report in reports
    )
    expected_definitions = {item["name"]: item for item in verification["quantities"]}
    definitions_consistent = bool(reports) and all(
        set(report.get("quantities", {})) == set(expected_definitions)
        and all(
            report["quantities"][name].get("definition") == definition
            for name, definition in expected_definitions.items()
        )
        for report in reports
    )
    stable = increasing and all(
        all(item["status"] == "pass" for item in comparison["quantities"].values())
        for comparison in comparisons[-2:]
    )
    solved = all(
        report.get("residual_convergence") == "converged"
        and report.get("conservation", {}).get("status") == "pass"
        for report in reports
    )
    consistent = (
        same_mesh
        and same_runtime
        and same_duration
        and schedule_consistent
        and definitions_consistent
    )
    status = "pass" if stable and solved and consistent else "fail"
    if (
        stable
        and consistent
        and all(
            report.get("residual_convergence") == "converged"
            and report.get("conservation", {}).get("status") in {"pass", "not_evaluated"}
            for report in reports
        )
        and any(
            report.get("conservation", {}).get("status") == "not_evaluated" for report in reports
        )
    ):
        status = "not_evaluated"
    wall_status = _wall_resolution_status(reports)
    if wall_status == "fail":
        status = "fail"
    elif wall_status == "not_evaluated":
        status = "not_evaluated"
    return {
        "status": status,
        "input_and_runtime_consistent": consistent,
        "same_mesh": same_mesh,
        "same_physical_duration": same_duration,
        "step_schedule_consistent": schedule_consistent,
        "quantity_definitions_consistent": definitions_consistent,
        "method": "two successive time-step observable differences; no extrapolated error bound",
        "comparisons": comparisons,
        "levels": reports,
        "scope": "Only the selected time observables and requested time-step sequence",
        "wall_resolution_status": wall_status,
    }


def _wall_resolution_status(reports: list[dict[str, Any]]) -> str:
    turbulent = [report for report in reports if report.get("turbulence_model", "none") != "none"]
    if not turbulent:
        return "not_required"
    statuses = [(report.get("wall_resolution") or {}).get("status") for report in turbulent]
    if "fail" in statuses:
        return "fail"
    return "pass" if statuses and all(status == "pass" for status in statuses) else "not_evaluated"


def _factors_increase(factors: list[Any]) -> bool:
    return (
        len(factors) >= 3
        and factors[0] == 1
        and all(
            isinstance(factor, int)
            and not isinstance(factor, bool)
            and isinstance(previous, int)
            and not isinstance(previous, bool)
            and factor > previous
            for previous, factor in zip(factors, factors[1:], strict=False)
        )
    )


def _temporal_schedule_consistent(reports: list[dict[str, Any]], factors: list[Any]) -> bool:
    if not _factors_increase(factors):
        return False
    base_step = reports[0].get("time_step_s")
    base_count = reports[0].get("time_steps")
    if (
        not isinstance(base_step, (int, float))
        or not math.isfinite(base_step)
        or base_step <= 0
        or not isinstance(base_count, int)
        or isinstance(base_count, bool)
        or base_count < 1
    ):
        return False
    for factor, report in zip(factors, reports, strict=True):
        step = report.get("time_step_s")
        count = report.get("time_steps")
        if (
            not isinstance(factor, int)
            or isinstance(factor, bool)
            or not isinstance(step, (int, float))
            or not math.isfinite(step)
            or not isinstance(count, int)
            or isinstance(count, bool)
            or not math.isclose(
                step,
                base_step / factor,
                rel_tol=TIME_SCHEDULE_RELATIVE_TOLERANCE,
                abs_tol=0,
            )
            or count != base_count * factor
        ):
            return False
    return True


def _same_physical_duration(reports: list[dict[str, Any]]) -> bool:
    if not reports:
        return False
    reference = reports[0].get("physical_time_s")
    if not isinstance(reference, (int, float)) or not math.isfinite(reference):
        return False
    for report in reports[1:]:
        duration = report.get("physical_time_s")
        if (
            not isinstance(duration, (int, float))
            or not math.isfinite(duration)
            or not math.isclose(
                duration,
                reference,
                rel_tol=TIME_SCHEDULE_RELATIVE_TOLERANCE,
                abs_tol=0,
            )
        ):
            return False
    return True
