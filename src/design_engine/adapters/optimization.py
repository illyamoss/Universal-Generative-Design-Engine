"""OpenMDAO driver adapter; candidate evaluation is supplied by the application."""

import itertools
import math
from collections.abc import Callable
from typing import Any

from design_engine.optimization_contracts import (
    ContinuousVariable,
    OptimizationCommon,
    SweepVariable,
)


class OptimizationFailure(Exception):
    """The selected OpenMDAO route could not produce an optimization result."""


class OptimizationCancelled(Exception):
    """The owning optimization job was cancelled or superseded."""


CandidateEvaluator = Callable[[dict[str, float]], dict[str, Any]]


def _openmdao() -> Any:
    try:
        import openmdao.api as om  # type: ignore[import-untyped]
    except ImportError as exc:
        raise OptimizationFailure("OpenMDAO is unavailable in the optimization worker") from exc
    return om


def versions() -> dict[str, str]:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return {name: version(name) for name in ("openmdao", "scipy")}
    except PackageNotFoundError as exc:
        raise OptimizationFailure(f"Optimization dependency is unavailable: {exc}") from exc


def _run_problem(
    arguments: OptimizationCommon,
    variables: list[SweepVariable | ContinuousVariable],
    evaluator: CandidateEvaluator,
    *,
    mode: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    om = _openmdao()
    names = [variable.name for variable in variables]
    response_names = list(
        dict.fromkeys(
            [arguments.objective.quantity, *(item.quantity for item in arguments.constraints)]
        )
    )
    response_index = {name: index for index, name in enumerate(response_names)}
    candidate_rows: list[dict[str, Any]] = []
    failed_objective = 1e30

    class EvaluationComponent(om.ExplicitComponent):  # type: ignore[misc, name-defined]
        def setup(self) -> None:
            self.declare_partials(of="*", wrt="*", method="fd")
            for index, _variable in enumerate(variables):
                self.add_input(f"x_{index}", val=0.0)
            self.add_output("driver_objective", val=failed_objective)
            self.add_output("evidence_gate", val=0.0)
            for index in range(len(response_names)):
                self.add_output(f"response_{index}", val=0.0)

        def compute(self, inputs: Any, outputs: Any) -> None:
            values = {name: float(inputs[f"x_{index}"][0]) for index, name in enumerate(names)}
            try:
                candidate = evaluator(values)
            except OptimizationCancelled:
                raise
            except Exception as exc:  # candidate-specific failures remain visible to the driver
                candidate = {"status": "failed", "error": str(exc), "values": values}
            candidate_rows.append(candidate)
            metrics = candidate.get("quantities", {})
            objective = metrics.get(arguments.objective.quantity, {}).get("value")
            if not isinstance(objective, (int, float)) or not math.isfinite(objective):
                outputs["driver_objective"] = failed_objective
                outputs["evidence_gate"] = 0.0
            else:
                outputs["driver_objective"] = (
                    -float(objective)
                    if arguments.objective.direction == "maximize"
                    else float(objective)
                )
                outputs["evidence_gate"] = 1.0 if candidate.get("adequacy") == "pass" else 0.0
            for quantity, index in response_index.items():
                value = metrics.get(quantity, {}).get("value", 0.0)
                outputs[f"response_{index}"] = (
                    float(value)
                    if isinstance(value, (int, float)) and math.isfinite(value)
                    else 0.0
                )

    problem = om.Problem(reports=False)
    problem.model.add_subsystem("evaluation", EvaluationComponent(), promotes=["*"])
    for index, variable in enumerate(variables):
        if isinstance(variable, SweepVariable):
            lower, upper = min(variable.values), max(variable.values)
        else:
            lower, upper = variable.lower, variable.upper
        problem.model.add_design_var(
            f"x_{index}",
            lower=lower,
            upper=upper,
            ref0=lower,
            ref=upper,
        )
    problem.model.add_objective("driver_objective")
    problem.model.add_constraint("evidence_gate", lower=1.0)
    for constraint in arguments.constraints:
        index = response_index[constraint.quantity]
        limits: dict[str, float] = {}
        if constraint.minimum is not None:
            limits["lower"] = constraint.minimum
        if constraint.maximum is not None:
            limits["upper"] = constraint.maximum
        problem.model.add_constraint(f"response_{index}", **limits)

    if mode == "sweep":
        sweep_variables = [
            variable for variable in variables if isinstance(variable, SweepVariable)
        ]
        if len(sweep_variables) != len(variables):
            raise OptimizationFailure("Sweep mode requires explicit candidate values")
        cases = [
            [(f"x_{index}", [value]) for index, value in enumerate(case)]
            for case in itertools.product(*(variable.values for variable in sweep_variables))
        ]
        problem.driver = om.DOEDriver(cases)
        expected_evaluations = len(cases)
    else:
        problem.driver = om.ScipyOptimizeDriver(optimizer="COBYLA", disp=False)
        problem.driver.opt_settings["maxiter"] = arguments.max_evaluations - 1
        problem.driver.opt_settings["tol"] = 0.01
        expected_evaluations = arguments.max_evaluations

    try:
        problem.setup()
        if mode != "sweep":
            for index, variable in enumerate(variables):
                assert isinstance(variable, ContinuousVariable)
                problem.set_val(f"x_{index}", variable.initial)
        driver_result = problem.run_driver()
        driver_failed = not driver_result.success
        driver = {
            "name": "OpenMDAO DOEDriver/ListGenerator"
            if mode == "sweep"
            else "OpenMDAO ScipyOptimizeDriver/COBYLA",
            "status": "completed_with_failure" if driver_failed else "completed",
            "termination_status": str(driver_result.exit_status),
            "evaluation_budget": arguments.max_evaluations,
            "expected_evaluations": expected_evaluations,
            "evaluations": len(candidate_rows),
            **({"design_range_tolerance": 0.01} if mode != "sweep" else {}),
        }
    except OptimizationCancelled:
        raise
    except Exception as exc:
        raise OptimizationFailure(f"OpenMDAO {mode} execution failed: {exc}") from exc
    finally:
        problem.cleanup()
    return candidate_rows, driver
